"""Ready-made roles: a member who boosts picks one from a list that staff chose (section 16, after the decisions of
2026-12-25). This is the normal way. A role of their own is an option next to it, see CustomRoles.py.

Staff choose the list with /boost setup, members pick with /boostrole choose (modules/BoostRole.py,
views/boosts/ReadyRoleMenu.py). choose() and give_back() talk to Discord, so they run in the queue, one at a time.

- Nothing is stored about the member: their pick is the role from the list that they have on Discord. So a role on the
  list that somebody got in another way counts too. Staff should only list roles that are meant for this.
- A role may not make anyone staff. That is checked when staff list it and again when a member picks it. If it became
  powerful later, whoever has it keeps it, like the perks: /boost setup and the permission check show the problem.
- After a boost, the timed action of the perks takes the role back (Perks.on_end). Boosting again in time cancels that.
- Taking a role off the list takes it from the boosters who picked it. A role that was deleted leaves the list by itself.
- A role from the list or a role of their own, never both. Picking here doesn't delete their own role, because they made
  that: they have to do it themselves. Making their own role does give this one back, since they can pick it again.
"""
from collections.abc import Awaitable, Callable
from functools import partial

import discord

from classes.automation.common import Refused
from classes.boosts import Perks
from classes.kernel import Modules
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import booster_role_problem
from classes.permissions.Roles import automatic_role_problem, safe_name
from classes.roles.RolePicks import say
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions
from resources.configs.ConfigMapping import ConfigMapping

KEY = ConfigMapping.BOOST_READY_ROLES

# (server, role) -> the problem staff were last told about, so they don't hear it again for every booster who tries.
_told: dict[tuple[int, int], str] = {}


def reset() -> None :
	"""Forgets what staff were told. For tests."""
	_told.clear()


# == Settings ==

def roles(guild: discord.Guild) -> list[discord.Role] :
	"""The roles on the list that still exist, highest first."""
	return Perks.roles(guild, KEY)


def set_roles(by: discord.Member, chosen: list[discord.Role]) -> None :
	"""Changes the list. Boosters lose a role that is taken off it. Raises Refused, and then nothing changed."""
	_, removed = Perks.change_list(by, KEY, chosen)
	for role in chosen :
		_told.pop((role.guild.id, role.id), None)
	for member in by.guild.premium_subscribers :
		if any(role in member.roles for role in removed) :
			Queue().add(_take_off(member, removed), priority=0)


async def _take_off(member: discord.Member, removed: list[discord.Role]) -> None :
	"""Unless staff put the role back meanwhile, or made it a perk."""
	member = member.guild.get_member(member.id)
	if member is not None :
		listed = {*roles(member.guild), *Perks.roles(member.guild)}
		await Perks.take(member, [role for role in removed if role not in listed], "No longer a role that boosters can pick")


# == What a member can pick and has ==

def options(guild: discord.Guild) -> list[discord.Role] :
	"""The roles that can be given now. Staff hear about the others."""
	return [role for role in roles(guild) if _problem(role) is None]


def held(member: discord.Member) -> list[discord.Role] :
	"""The roles from the list that the member has. Never a perk: that isn't theirs to change."""
	perks = Perks.roles(member.guild)
	return [role for role in roles(member.guild) if role in member.roles and role not in perks]


def refusal(member: discord.Member) -> str | None :
	"""Why this member can't pick a role now, or None."""
	guild = member.guild
	if not Modules.is_enabled(guild.id, Modules.BOOSTS) :
		return str(Modules.ModuleDisabled(Modules.get(Modules.BOOSTS)))
	if not roles(guild) :
		return "This server has no ready-made roles for boosters. If it lets you make your own, use `/boostrole set`."
	if member.premium_since is None :
		return "Only members who boost this server can pick one of these roles."
	if BoosterRoleTransactions().get(guild.id, member.id) is not None :
		return ("You have a role of your own here, and you can't have both. Delete it with `/boostrole remove` first, then "
		        "pick a role.")
	return None


def _problem(role: discord.Role) -> str | None :
	"""Why the role can't be given now, or None. Tells staff."""
	why = automatic_role_problem(role, "boosters can't pick it")
	if why :
		_tell_staff(role, why)
	return why


def _tell_staff(role: discord.Role, problem: str) -> None :
	key = (role.guild.id, role.id)
	if _told.get(key) != problem :
		_told[key] = problem
		LogRouter.post(role.guild, LogCategory.MODERATION, booster_role_problem(problem))


# == Picking ==

async def choose(member: discord.Member, role_id: int) -> str :
	"""Gives the member this role instead of the one they had. Returns the answer for them. Raises Refused. Everything is
	checked here again: things can have changed while the menu was open."""
	member = await _as_they_are(member)
	guild = member.guild
	if why := refusal(member) :
		raise Refused(why)
	role = guild.get_role(role_id)
	if role is None or role not in roles(guild) :
		raise Refused("That role isn't on the list any more. Use `/boostrole choose` again.")
	if role in member.roles :
		await _take(member, [other for other in held(member) if other != role])
		return f"You already have {role.mention}."
	if _problem(role) :
		raise Refused(f"**{safe_name(role.name)}** can't be given right now. I told the server's staff.")
	# First the old one: if something fails halfway, they have too few roles and not too many.
	had = await _take(member, held(member))
	try :
		await member.add_roles(role, reason="Picked by a booster")
	except discord.Forbidden :
		_tell_staff(role, f"Discord didn't let me give **{safe_name(role.name)}**.")
		raise Refused(f"Discord didn't let me give you **{safe_name(role.name)}**. I told the server's staff."
		              + (f" You no longer have {_names(had)}, but you can pick it again." if had else "")) from None
	return f"You now have {role.mention}" + (f" instead of {_names(had)}." if had else ".")


async def give_back(member: discord.Member) -> str :
	"""Takes off the role that the member picked. Also after their boost, so they don't have to wait. Raises Refused."""
	had = await drop(member)
	if not had :
		raise Refused("You don't have a booster role that I can take off.")
	return f"You no longer have {_names(had)}."


async def drop(member: discord.Member) -> list[discord.Role] :
	"""Takes off the role that the member picked, if they have one. Returns what they had. Raises Refused if it stays."""
	if not roles(member.guild) :
		return []
	member = await _as_they_are(member)
	return await _take(member, held(member))


async def _as_they_are(member: discord.Member) -> discord.Member :
	"""The member as Discord knows them now. The bot's own list is late after a role change, and with two quick picks they
	would end up with two roles."""
	try :
		return await member.guild.fetch_member(member.id)
	except discord.NotFound :
		raise Refused("You're no longer in this server.") from None


async def _take(member: discord.Member, unwanted: list[discord.Role]) -> list[discord.Role] :
	stuck = await Perks.take(member, unwanted, "Given back by a booster")
	if stuck :
		raise Refused(f"I couldn't take {_names(stuck)} off you, so I stopped. I told the server's staff.")
	return unwanted


def _names(some: list[discord.Role]) -> str :
	return ", ".join(role.mention for role in some)


# == Answering ==

def answer_later(interaction: discord.Interaction, work: Callable[[], Awaitable[str]],
                 show: Callable[[str], Awaitable[None]] | None = None) -> None :
	"""Does the work in the queue and shows its answer privately. One at a time, so two commands from the same member never
	make two roles. The interaction must be deferred already. `show` is for an answer in another place."""
	show = show or partial(say, interaction)

	async def run() -> None :
		try :
			answer = await work()
		except Refused as refused :
			answer = f"❌ {refused}"
		except Exception :
			await show("❌ Something went wrong. Try again later.")
			raise
		await show(answer)

	Queue().add(run(), priority=2)
