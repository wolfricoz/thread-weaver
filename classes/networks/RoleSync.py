"""Role sync in a server network (section 18, runbook item 18-2).

The owner makes pairs: a role in the home server, and the role it gives in another server of the network. It goes one
way, from the home server. Two pairs may give the same role: a member keeps it while they have either of the home roles.

**When.** listeners/NetworkRoles.py calls changed(), joined() and left(). Each queues one task per member and server,
which looks at the pairs, the servers and the member as they are at that moment, so a role that was given and taken again
in between is no problem. Changes that the bot makes itself in another server come back as events too, but nothing
follows from them: only the home server's roles count, a server is in one network, and the home server never gets a role
from a pair.

**Giving.** Never to bots, and not before the member
- got the server's verified role, if the owner picked one (/network verified). AgeVerifier gives that role. If it was
  deleted, or the setting can't be read, nobody gets synced roles;
- accepted Discord's rules screening: getting a role would let them skip it.

**Taking.** Only when Discord says that a member lost the home role, or left the home server with it. The bot doesn't
store who got a role from it, so it can't tell a synced role from one that staff gave by hand:
- someone who has the role but lost no home role, keeps it. That goes for removing a pair, linking servers, and roles
  that were lost while the bot was offline or the network was paused. /network rolesync list counts them.
- someone who does lose the home role loses the other role too, also if staff gave it to them.
- after someone left, Discord is asked whether they're really gone, one member at a time. An outage never looks like
  everyone left.
- a home role that was deleted isn't a role that members lost: its pairs go, their roles stay.

**Catching up.** A new pair, and every hour for all of them (tasks/NetworkTask.py, the first time right after a start):
GiveMissing gives members the roles they miss. Finding them costs no requests to Discord; it compares the members that
the bot has in memory. Then it takes one member per turn in the queue's low lane, so other work goes first.
"""
import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable

import discord

from classes.automation.common import Refused, log_change_by
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import role_not_given, role_not_taken, role_sync
from classes.networks import Networks
from classes.networks.Networks import Paused
from classes.permissions.Roles import automatic_role_problem, cannot_give, safe_name
from classes.support.PermissionNotice import PermissionNotice
from database.database import RoleSyncPairs, ServerNetworks
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions
from database.transactions.NetworkTransactions import NetworkTransactions
from database.transactions.RoleSyncTransactions import RoleSyncTransactions
from resources.configs.ConfigMapping import ConfigMapping

REASON = "Role sync with the home server of the network"
# Seconds between two progress messages.
PROGRESS_EVERY = 10

# GiveMissing that didn't get a turn for this long is gone: a developer can empty the queue.
GONE_AFTER = 1800

Progress = Callable[[str], Awaitable]
# Server -> when GiveMissing last had a turn there (monotonic), so the next hour doesn't start it twice.
_busy: dict[int, float] = {}
# Which bot this is. A join handler only gets the member.
_bot: discord.Client | None = None


def connect(bot: discord.Client) -> None :
	"""Called by listeners/NetworkRoles.py when it loads."""
	global _bot
	_bot = bot


def reset() -> None :
	"""For tests."""
	_busy.clear()


# == The verified role ==

def verified_id(guild_id: int) -> int | None :
	"""The role that members need before they get synced roles. None: they need none. 0: it can't be read, which is not
	the same as none."""
	value = ConfigData().get_guild(guild_id).get(ConfigMapping.NETWORK_VERIFIED_ROLE)
	if value is None :
		return None
	value = str(value).strip()
	return int(value) if value.isdecimal() else 0


def verified_problem(guild: discord.Guild) -> str | None :
	"""Why nobody can get synced roles in this server, or None."""
	role_id = verified_id(guild.id)
	if role_id is None or guild.get_role(role_id) is not None :
		return None
	return "The verified role no longer exists, so nobody gets synced roles here. Pick another one with `/network verified`."


def set_verified(by: discord.Member, role: discord.Role | None) -> None :
	"""Picks the verified role; None: members need none. Only for the owner. Raises Refused."""
	if by.id != by.guild.owner_id :
		raise Refused(Networks.NOT_OWNER)
	guild = by.guild
	if role is None :
		ConfigData().remove_key(guild.id, ConfigMapping.NETWORK_VERIFIED_ROLE)
	else :
		if role.is_default() :
			raise Refused("Everyone has that role. Pick the one that members get when they're verified.")
		if network := NetworkTransactions().for_server(guild.id) :
			if any(role.id in (pair.home_role_id, pair.target_role_id) for pair in RoleSyncTransactions().for_network(network.id)) :
				raise Refused(f"**{safe_name(role.name)}** is in a role pair. Remove that pair first, with `/network rolesync "
				              f"remove` in the home server.")
		ConfigData().add_key(guild.id, ConfigMapping.NETWORK_VERIFIED_ROLE, role.id, overwrite=True)
	log_change_by(guild, by, ConfigMapping.NETWORK_VERIFIED_ROLE, role.mention if role else None)


def waits(member: discord.Member) -> bool :
	"""Whether the member can't get synced roles yet."""
	needed = verified_id(member.guild.id)
	return member.pending or needed is not None and member.get_role(needed) is None


# == Which roles ==

def target_problem(role: discord.Role) -> str | None :
	"""Why a pair can't give this role. Asked when the pair is made, and each time the role is given."""
	if why := automatic_role_problem(role, "it can't be synced") :
		return why
	if role.id == verified_id(role.guild.id) :
		return f"**{safe_name(role.name)}** is the verified role, so it can't be synced: members have to verify there."
	if BoosterRoleTransactions().is_booster_role(role.id) :
		return f"**{safe_name(role.name)}** belongs to a member who boosts the server, so it can't be synced."
	return None


def home_problem(role: discord.Role) -> str | None :
	"""Why a pair can't follow this role."""
	if role.is_default() :
		return "Everyone has the @\u200beveryone role. Pick another one."
	if role.id == verified_id(role.guild.id) :
		return f"**{safe_name(role.name)}** is the verified role, so it can't be synced."
	return None


def pair_problem(home: discord.Guild | None, target: discord.Guild | None, pair: RoleSyncPairs) -> str | None :
	"""What stops this pair, for the list and the dashboard. A server that isn't there is reported elsewhere."""
	if home is not None and home.get_role(pair.home_role_id) is None :
		return "The role in the home server was deleted."
	if target is None :
		return None
	role = target.get_role(pair.target_role_id)
	return target_problem(role) if role is not None else "The role in the other server was deleted."


def any_problem(home: discord.Guild, pairs: list[RoleSyncPairs]) -> bool :
	"""Whether something stops one of these pairs, for the permission check."""
	return _bot is not None and any(pair_problem(home, _bot.get_guild(pair.target_server_id), pair) for pair in pairs)


# == Making pairs: only the owner, in the home server ==

def _home_network(by: discord.Member) -> ServerNetworks :
	network = Networks.own_network(by)
	if network.home_server_id != by.guild.id :
		raise Refused("Roles are synced from the network's home server. Use this command there.")
	return network


async def add_pair(bot, by: discord.Member, home_role: discord.Role, server_id: int, role_id: int) -> RoleSyncPairs :
	"""Makes a pair. Call sync_now() next, to give the role to who should have it already."""
	network = _home_network(by)
	await Networks.home_of(bot, network)
	if server_id == by.guild.id or server_id not in NetworkTransactions().member_ids(network.id) :
		raise Refused("Pick another server that is in this network.")
	guild = await Networks.server_of(bot, network, server_id)
	role = guild.get_role(role_id)
	if role is None :
		raise Refused("That role isn't in the other server. Pick one from the list.")
	if why := home_problem(home_role) or target_problem(role) :
		raise Refused(why)
	pair = Networks.checked(RoleSyncTransactions().add, network.id, home_role.id, guild.id, role.id, by.id)
	log_change_by(by.guild, by, "role sync", f"{home_role.mention} gives **{safe_name(role.name)}** in {safe_name(guild.name)}")
	log_change_by(guild, by, "role sync", f"the network gives {role.mention}")
	return pair


def remove_pair(bot, by: discord.Member, pair_id: int) -> RoleSyncPairs :
	"""Removes a pair. Members keep the role."""
	pair = RoleSyncTransactions().remove(_home_network(by).id, pair_id)
	if pair is None :
		raise Refused("There is no such role pair.")
	log_change_by(by.guild, by, "role sync", f"<@&{pair.home_role_id}> no longer gives a role in "
	                                         f"{Networks.name_of(bot, pair.target_server_id)}")
	if guild := bot.get_guild(pair.target_server_id) :
		log_change_by(guild, by, "role sync", f"the network no longer gives <@&{pair.target_role_id}>")
	return pair


def pairs_of(by: discord.Member) -> list[RoleSyncPairs] :
	"""The pairs that `by` can see and change here: those of their own network, in its home server."""
	return RoleSyncTransactions().for_network(_home_network(by).id)


def forget_role(role: discord.Role) -> None :
	"""The role was deleted. The verified role stays in the settings: without it nobody gets roles, instead of everyone."""
	if count := RoleSyncTransactions().forget_role(role.id) :
		LogRouter.post(role.guild, LogCategory.BOT_SETTINGS, role_sync(
			f"{count} role pair(s) of the server network were removed, because **{safe_name(role.name)}** was deleted. Members "
			f"keep the roles they have."))


# == What the events say ==

def _ids(roles: Iterable[discord.Role]) -> frozenset[int] :
	return frozenset(role.id for role in roles)


def _network_for(guild_id: int, user: discord.abc.User) -> ServerNetworks | None :
	"""The network of the server, if this user's roles matter for it."""
	if user.bot or not Modules.is_enabled(guild_id, Modules.NETWORKS) :
		return None
	return NetworkTransactions().for_server(guild_id)


def _is_there(guild: discord.Guild | None, user_id: int) -> bool :
	"""Whether the user can be in this server. If the bot doesn't know all members, they can."""
	return guild is not None and (not guild.chunked or guild.get_member(user_id) is not None)


def changed(bot, before: discord.Member, after: discord.Member) -> None :
	"""A member changed in some way."""
	had, has = _ids(before.roles), _ids(after.roles)
	if had == has and before.pending == after.pending or (network := _network_for(after.guild.id, after)) is None :
		return
	if network.home_server_id == after.guild.id :
		targets = {pair.target_server_id for pair in RoleSyncTransactions().for_network(network.id)
		           if pair.home_role_id in had ^ has}
		_queue(bot, network, targets, after.id, lost=had - has)
	elif waits(before) and not waits(after) and RoleSyncTransactions().for_target(network.id, after.guild.id) :
		_queue(bot, network, {after.guild.id}, after.id)


def joined(member: discord.Member) -> None :
	"""A member joined a server (listeners/MemberJoins.py)."""
	network = _network_for(member.guild.id, member)
	if network is None or network.home_server_id == member.guild.id or waits(member) :
		return
	if RoleSyncTransactions().for_target(network.id, member.guild.id) :
		_queue(_bot, network, {member.guild.id}, member.id)


def left(bot, guild_id: int, user: discord.User | discord.Member) -> None :
	"""A member left, was kicked or was banned."""
	network = _network_for(guild_id, user)
	if network is None or network.home_server_id != guild_id :
		return
	# Without the member in memory it isn't known which roles they had, so any pair can have given them a role.
	had = _ids(user.roles) if isinstance(user, discord.Member) else None
	lost, targets = set(), set()
	for pair in RoleSyncTransactions().for_network(network.id) :
		if had is None or pair.home_role_id in had :
			lost.add(pair.home_role_id)
			if _is_there(bot.get_guild(pair.target_server_id), user.id) :
				targets.add(pair.target_server_id)
	if targets :
		Queue().add(_after_leaving(bot, network, user.id, frozenset(lost), targets))


async def _after_leaving(bot, network: ServerNetworks, user_id: int, lost: frozenset[int], targets: set[int]) -> None :
	"""Asks Discord whether they're really gone before anything is taken from them."""
	home = bot.get_guild(network.home_server_id)
	if home is None or home.unavailable :
		return
	try :
		# They can be back already. What they have now isn't lost.
		lost -= _ids((await home.fetch_member(user_id)).roles)
	except discord.NotFound :
		pass
	except discord.HTTPException as e :
		logging.warning(f"Role sync: Discord didn't say whether a member left {home.id}, so nothing was taken: {e}")
		LogRouter.post(home, LogCategory.MODERATION, role_sync(
			f"⚠️ Discord didn't tell me whether <@{user_id}> really left, so they keep their roles in the other servers of the "
			f"network."))
		return
	if lost :
		_queue(bot, network, targets, user_id, lost)


def _queue(bot, network: ServerNetworks, targets: set[int], user_id: int, lost: frozenset[int] = frozenset()) -> None :
	for server_id in sorted(targets) :
		if server_id != network.home_server_id and _is_there(bot.get_guild(server_id), user_id) :
			Queue().add(sync_member(bot, network.id, server_id, user_id, lost))


# == Giving and taking ==

async def _member(guild: discord.Guild, user_id: int, ask: bool = False) -> discord.Member | None :
	"""The member, or None if they aren't in the server. Discord is asked if the bot doesn't know all members, or with `ask`."""
	found = guild.get_member(user_id)
	if found is None and (ask or not guild.chunked) :
		try :
			found = await guild.fetch_member(user_id)
		except discord.NotFound :
			pass
	return found


async def _link(bot, network_id: int, server_id: int) -> tuple[discord.Guild, discord.Guild, list[RoleSyncPairs]] :
	"""The home server, the other server and its pairs, if roles may be synced there now. Raises Paused."""
	network = NetworkTransactions().get(network_id)
	if network is None or server_id == network.home_server_id :
		raise Paused("The network no longer exists.")
	home = await Networks.home_of(bot, network)
	guild = await Networks.server_of(bot, network, server_id)
	return home, guild, RoleSyncTransactions().for_target(network_id, server_id)


async def sync_member(bot, network_id: int, server_id: int, user_id: int, lost: frozenset[int] = frozenset()) -> None :
	"""Gives a member the roles they should have in this server, and takes those that they had for the home roles in
	`lost`, unless another home role still gives them."""
	try :
		home, guild, pairs = await _link(bot, network_id, server_id)
	except Paused as why :
		logging.info(f"Role sync to {server_id} skipped: {why}")
		return
	member = await _member(guild, user_id)
	if member is None or member.bot :
		return
	# Before anything is taken: someone the bot doesn't know can still be there, with another role that gives the same one.
	source = await _member(home, user_id, ask=bool(lost))
	held = _ids(source.roles) if source else frozenset()
	due = {pair.target_role_id for pair in pairs if pair.home_role_id in held}
	# A home role that is gone was deleted, not taken from this member.
	over = {pair.target_role_id for pair in pairs if pair.home_role_id in lost and home.get_role(pair.home_role_id)} - due
	for role_id in sorted(over - {verified_id(guild.id)}) :
		await _take(member, guild.get_role(role_id))
	if not waits(member) and not verified_problem(guild) :
		for role_id in sorted(due) :
			await _give(member, guild.get_role(role_id))


async def _give(member: discord.Member, role: discord.Role | None) -> str | None :
	"""Returns why it didn't work, or None."""
	if role is None or role in member.roles :
		return None
	why = target_problem(role)
	if why is None :
		try :
			await member.add_roles(role, reason=REASON)
			return None
		except discord.NotFound :  # they left just now
			return None
		except discord.HTTPException as e :
			why = _refusal(e, f"give **{safe_name(role.name)}**")
	await _report(role, role_not_given(member, why))
	return why


async def _take(member: discord.Member, role: discord.Role | None) -> None :
	if role is None or role not in member.roles :
		return
	why = cannot_give(role)
	if why is None :
		try :
			await member.remove_roles(role, reason=REASON)
			return
		except discord.NotFound :
			return
		except discord.HTTPException as e :
			why = _refusal(e, "do it")
	await _report(role, role_not_taken(member, role, why))


def _refusal(error: discord.HTTPException, what: str) -> str :
	logging.warning(f"Role sync: Discord answered {error.status}")
	return f"Discord didn't let me {what}." if isinstance(error, discord.Forbidden) else "Discord didn't answer."


async def _report(role: discord.Role, entry) -> None :
	"""Tells staff of the server where it went wrong."""
	me = role.guild.me
	LogRouter.post(role.guild, LogCategory.MODERATION, entry)
	if not me.guild_permissions.manage_roles or role >= me.top_role :
		await PermissionNotice.notify(role.guild, missing=["manage_roles"], purpose="give and take the synced roles")


# == Catching up ==

def missing(home: discord.Guild, guild: discord.Guild, pairs: list[RoleSyncPairs]) -> tuple[list[int], int] :
	"""Who misses a role that the pairs give them, and how many of the others still wait. From memory. Pairs that can't
	work now are left out."""
	works = [(pair.home_role_id, role) for pair in pairs
	         if (role := guild.get_role(pair.target_role_id)) is not None and target_problem(role) is None]
	found, waiting = [], 0
	for member in guild.members if works and not verified_problem(guild) else () :
		source = None if member.bot else home.get_member(member.id)
		if source is None :
			continue
		if any(source.get_role(home_id) and not member.get_role(role.id) for home_id, role in works) :
			if waits(member) :
				waiting += 1
			else :
				found.append(member.id)
	return found, waiting


def without_home_role(home: discord.Guild, guild: discord.Guild, pair: RoleSyncPairs, pairs: list[RoleSyncPairs]) -> int :
	"""How many members have the pair's role in the other server, but no home role that gives it. From memory."""
	givers = {other.home_role_id for other in pairs if other.target_role_id == pair.target_role_id}
	return sum(not ((source := home.get_member(member.id)) and any(map(source.get_role, givers)))
	           for member in guild.members if member.get_role(pair.target_role_id) and not member.bot)


class GiveMissing :
	"""Gives everyone the roles they miss in one server, one member at a time."""

	def __init__(self, bot, network_id: int, home: discord.Guild, guild: discord.Guild, members: list[int], waiting: int = 0,
	             progress: Progress | None = None) :
		self.bot, self.network_id, self.home, self.guild = bot, network_id, home, guild
		self.members = deque(members)
		self.total, self.waiting, self.given = len(members), waiting, 0
		self.stopped: str | None = None
		self.progress = progress
		self._told = time.monotonic()

	def start(self) -> None :
		_busy[self.guild.id] = time.monotonic()
		Queue().add(self._turn(), priority=0)

	async def _turn(self) -> None :
		"""One turn in the queue. It books the next one, so the queue never holds more than one task of this."""
		try :
			await self._next()
		except Exception as e :
			logging.error(f"Role sync to {self.guild.id} stopped: {type(e).__name__}", exc_info=True)
			self.stopped = "Something went wrong. I'll try again within an hour."
		if self.members and not self.stopped :
			self.start()
			if time.monotonic() - self._told > PROGRESS_EVERY :
				await self._tell(f"Giving roles in **{safe_name(self.guild.name)}**: {self.total - len(self.members)} of "
				                 f"{self.total} members done.")
			return
		_busy.pop(self.guild.id, None)
		if self.progress and not await self._tell(self.result()) :
			LogRouter.post(self.home, LogCategory.BOT_SETTINGS, role_sync(self.result()))

	async def _next(self) -> None :
		"""Gives the next member their roles, once everything that must be true was checked again."""
		try :
			home, guild, pairs = await _link(self.bot, self.network_id, self.guild.id)
		except Paused as why :
			self.stopped = str(why)
			return
		works = {pair.home_role_id : [] for pair in pairs}
		for pair in pairs :
			role = guild.get_role(pair.target_role_id)
			if role is not None and target_problem(role) is None :
				works[pair.home_role_id].append(role)
		if verified_problem(guild) or not any(works.values()) :
			self.stopped = verified_problem(guild) or "The roles can't be given any more. `/network rolesync list` says why."
			return
		user_id = self.members.popleft()
		member, source = guild.get_member(user_id), home.get_member(user_id)
		if member is None or source is None or waits(member) :
			return
		misses = {role for home_id, roles in works.items() if source.get_role(home_id) for role in roles
		          if role not in member.roles}
		for role in sorted(misses) :
			if why := await _give(member, role) :
				# It would go wrong for everyone, and staff would hear about each of them.
				self.stopped = why
				return
		self.given += bool(misses)

	def result(self) -> str :
		lines = [f"Role sync with **{safe_name(self.guild.name)}** " + ("stopped." if self.stopped else "is up to date."),
		         f"Members who got a role: {self.given}."]
		if self.waiting :
			lines.append(f"Members who first have to verify or accept the rules there: {self.waiting}.")
		if self.stopped :
			lines.append(f"⚠️ {self.stopped}")
		return "\n".join(lines)

	async def _tell(self, text: str) -> bool :
		"""Shows it to whoever waits for it. False if that isn't possible: after 15 minutes Discord no longer lets the bot
		change its answer to a command."""
		self._told = time.monotonic()
		try :
			await self.progress(text)
			return True
		except discord.HTTPException as e :
			logging.info(f"Couldn't show the progress of a role sync: {e}")
			return False


async def sync_now(bot, network_id: int, server_id: int, progress: Progress | None = None) -> GiveMissing :
	"""Starts giving everyone in this server the roles they miss. `total` of what it returns is how many members that are;
	with 0 it's done already. `progress` gets a line of text now and then, and the result at the end. Raises Paused."""
	home, guild, pairs = await _link(bot, network_id, server_id)
	members, waiting = missing(home, guild, pairs)
	job = GiveMissing(bot, network_id, home, guild, members, waiting, progress)
	if members :
		job.start()
	return job


async def catch_up(bot) -> None :
	"""Every network, for what the events missed: while the bot was offline, or the network or a server was paused."""
	for network in NetworkTransactions().all() :
		for server_id in sorted({pair.target_server_id for pair in RoleSyncTransactions().for_network(network.id)}) :
			if time.monotonic() - _busy.get(server_id, -GONE_AFTER) < GONE_AFTER :
				continue
			try :
				await sync_now(bot, network.id, server_id)
			except Paused as why :
				logging.info(f"Role sync to {server_id} skipped: {why}")
			except Exception as e :
				logging.error(f"Role sync to {server_id} failed: {type(e).__name__}", exc_info=True)
			await asyncio.sleep(0)
