"""Anti-nuke: stops a staff account, or a bot, that takes the server apart (section 03, runbook item 03-8).

Discord's audit log says who did what. listeners/AuditLogListener.py passes every new entry to on_entry(), which counts
per person, in memory, what they did in the last 10 minutes. At a limit it responds:

- alert : tell staff and the owner, nothing else.
- strip : take all their roles (quarantine), and tell. The roles are saved first; staff put them back with one button, within 90 days.
- kick  : strip, then kick, as a case. There is no ban: bans belong to Banwatch.
- panic : strip, then lock the whole server with panic mode.

Every response also saves a snapshot of the channels, with those that were just deleted (ServerSnapshots.py). The alert
gets a button to restore them.

It is off until the owner switches it on (/antinuke switch), and only the owner changes it. It never acts on:
- the owner, the trusted list (antinuke_trusted: members and bots), and this bot itself;
- anyone, if it can't read the trusted list or can't save the roles first. It then only tells.

What it can't do is told too: roles that aren't below the bot's own, and the role Discord gives a bot, can't be taken.
out_of_reach() lists the staff roles it has no power over, for setup and the permission check (11-2).

Discord's audit log names this bot for what staff do with its commands. For a kick, modules/Moderation.py calls
kicked_by_command(), so /kick isn't a way around the limit.
"""
import asyncio
import logging
import time
import weakref
from collections import deque
from dataclasses import dataclass
from enum import StrEnum

import discord
from discord import AuditLogAction
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Modules
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation.Cases import CaseError, open_case
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Dangerous import dangerous_in, is_dangerous, newly_dangerous
from classes.permissions.Roles import cannot_give, safe_name
from classes.permissions.Writer import is_own_change
from classes.safety import Alerts, Lockdown, Panic, ServerSnapshots, Settings, Snapshots
from classes.safety.Background import spawn, urgent
from classes.staffmode import Settings as StaffMode
from classes.support import RetentionPolicy
from classes.support.PermissionNotice import humanize_permission
from data.enums.Cases import CaseSource, CaseType
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from project.data import BOT_NAME
from resources.configs.ConfigMapping import ConfigMapping

# How long something counts, in seconds.
WINDOW = 600
MAX_LIMIT = 100
MAX_TRUSTED = 50
# After telling about someone it couldn't stop, stay quiet about the same thing for this long.
QUIET = 60
# Clean up the counters when there are this many.
MANY = 1000
# How long the roles it took can be given back. The daily retention runner deletes them after that.
KEPT_DAYS = RetentionPolicy.QUARANTINE_RETENTION_DAYS
NO_ROLES = (f"I have no roles to give back to them. They have them back already, or I didn't take any, or that was more "
            f"than {KEPT_DAYS} days ago. In that case I no longer know which roles they had, so give them by hand.")


class Threat(StrEnum) :
	"""What anti-nuke watches."""
	CHANNEL_DELETE = "channel_delete"
	ROLE_DELETE = "role_delete"
	KICK = "kick"
	BAN = "ban"
	WEBHOOK = "webhook"
	PRUNE = "prune"
	GRANT = "grant"
	BOT_ADD = "bot_add"


class Response(StrEnum) :
	"""What happens at a limit."""
	ALERT = "alert"
	STRIP = "strip"
	KICK = "kick"
	PANIC = "panic"


# Per threat: the default limit, what the setting is called, and what someone did ({n} times).
WATCHED = {
	Threat.CHANNEL_DELETE : (3, "Channels deleted", "deleted {n} channel(s)"),
	Threat.ROLE_DELETE    : (3, "Roles deleted", "deleted {n} role(s)"),
	Threat.KICK           : (5, "Members kicked", "kicked {n} member(s)"),
	Threat.BAN            : (5, "Members banned", "banned {n} member(s)"),
	Threat.WEBHOOK        : (5, "Webhooks made", "made {n} webhook(s)"),
	Threat.PRUNE          : (1, "Inactive members pruned", "pruned members {n} time(s)"),
	Threat.GRANT          : (1, "Staff permissions given to a role or member", "gave out staff permissions {n} time(s)"),
	Threat.BOT_ADD        : (1, "Bots added", "added {n} bot(s)"),
}
RESPONSES = {
	Response.ALERT : "only tell staff",
	Response.STRIP : "take their roles",
	Response.KICK  : "take their roles and kick them",
	Response.PANIC : "take their roles and switch panic mode on",
}
LIMIT_KEYS = {threat : ConfigMapping[f"ANTINUKE_LIMIT_{threat.name}"] for threat in Threat}
RESPONSE_KEYS = {threat : ConfigMapping[f"ANTINUKE_RESPONSE_{threat.name}"] for threat in Threat}
SIMPLE = {
	AuditLogAction.channel_delete : Threat.CHANNEL_DELETE,
	AuditLogAction.role_delete    : Threat.ROLE_DELETE,
	AuditLogAction.kick           : Threat.KICK,
	AuditLogAction.ban            : Threat.BAN,
	AuditLogAction.webhook_create : Threat.WEBHOOK,
	AuditLogAction.member_prune   : Threat.PRUNE,
	AuditLogAction.bot_add        : Threat.BOT_ADD,
}

Key = tuple[int, int, Threat]  # server, who, what
_seen: dict[Key, deque[float]] = {}
_told: dict[Key, float] = {}
_turns: weakref.WeakValueDictionary[tuple[int, int], asyncio.Lock] = weakref.WeakValueDictionary()


class AntiNukeError(Exception) :
	"""Why something couldn't be done. The message is for staff."""


@dataclass
class Stripped :
	"""How taking someone's roles went."""
	row_id: int | None = None
	taken: tuple[discord.Role, ...] = ()
	left: tuple[discord.Role, ...] = ()  # with staff permissions, that couldn't be taken
	problem: str | None = None


# == Settings ==

def is_on(guild_id: int) -> bool :
	return Modules.is_enabled(guild_id, Modules.SAFETY) and Settings.switched_on(guild_id, ConfigMapping.ANTINUKE_ENABLED)


def limit_of(guild_id: int, threat: Threat) -> int :
	"""How many times is too many. 0: this isn't watched."""
	return min(Settings.number(guild_id, LIMIT_KEYS[threat], WATCHED[threat][0]), MAX_LIMIT)


def response_to(guild_id: int, threat: Threat) -> Response :
	stored = Settings.text(guild_id, RESPONSE_KEYS[threat]).lower()
	return Response(stored) if stored in set(Response) else Response.STRIP


def trusted(guild_id: int) -> list[int] :
	return [row.user_id for row in AntiNukeTransactions().trusted(guild_id)]


def trust(by: discord.Member, user: discord.abc.User) -> str :
	"""Puts a member or bot on the trusted list. Only for the owner. Returns the reply."""
	_owner_only(by)
	if user.id in (by.guild.owner_id, by.guild.me.id) :
		raise AntiNukeError("You and I are always trusted.")
	found = trusted(by.guild.id)
	if user.id in found :
		raise AntiNukeError(f"{user.mention} is on the trusted list already.")
	if len(found) >= MAX_TRUSTED :
		raise AntiNukeError(f"The trusted list can hold {MAX_TRUSTED} members and bots.")
	AntiNukeTransactions().trust(by.guild.id, user.id, by.id)
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.antinuke_trust(by, user, True))
	return f"{user.mention} is trusted now: anti-nuke ignores everything they do."


def untrust(by: discord.Member, user_id: int) -> str :
	_owner_only(by)
	if not AntiNukeTransactions().untrust(by.guild.id, user_id) :
		raise AntiNukeError("They aren't on the trusted list.")
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.antinuke_trust(by, discord.Object(user_id), False))
	return f"<@{user_id}> is no longer trusted."


def _owner_only(by: discord.Member) -> None :
	if by.id != by.guild.owner_id :
		raise AntiNukeError("Only the server owner can change this.")


def out_of_reach(guild: discord.Guild) -> list[discord.Role] :
	"""Roles with staff permissions that someone has and the bot can't take away: they aren't below its own role."""
	return [role for role in reversed(guild.roles)
	        if not role.is_default() and not role.managed and is_dangerous(role) and role >= guild.me.top_role
	        and any(member.id not in (guild.owner_id, guild.me.id) for member in role.members)]


def untrusted_bots(guild: discord.Guild) -> list[discord.Member] :
	"""Other bots with staff permissions that aren't trusted: one that kicks or bans a lot could trip a limit."""
	known = set(trusted(guild.id)) | {guild.me.id}
	return [member for member in guild.members
	        if member.bot and member.id not in known and dangerous_in(member.guild_permissions)]


# == Watching ==

def on_entry(entry: discord.AuditLogEntry) -> None :
	"""Looks at a new audit log entry. Returns at once: a response runs on its own."""
	if entry.user_id is None or not is_on(entry.guild.id) or is_own_change(entry) :
		return
	found = threat_in(entry)
	if found :
		saw(entry.guild, entry.user_id, *found)


def kicked_by_command(guild: discord.Guild, moderator_id: int) -> None :
	"""Counts a kick that someone made with this bot."""
	if is_on(guild.id) :
		saw(guild, moderator_id, Threat.KICK)


def threat_in(entry: discord.AuditLogEntry) -> tuple[Threat, str] | None :
	"""What an entry is a sign of, with details for the alert. None for everything else, and when data is missing."""
	if entry.action in SIMPLE :
		threat, target_id = SIMPLE[entry.action], getattr(entry.target, "id", None)
		return threat, f"The bot is <@{target_id}>." if threat == Threat.BOT_ADD and target_id else ""
	me, own_role = entry.guild.me, entry.guild.self_role
	if entry.action == AuditLogAction.member_role_update :
		# The Staff mode role, and the role that approves staff mode (17), are power too, whatever their permissions are.
		watched = StaffMode.watched(entry.guild.id)
		given = [role for role in getattr(entry.changes.after, "roles", None) or ()
		         if isinstance(role, discord.Role) and (is_dangerous(role) or role.id in watched)]
		member_id = getattr(entry.target, "id", None)
		if given and member_id and not (me and member_id == me.id) :
			return Threat.GRANT, f"They gave <@{member_id}> {_names(given)}."
	elif entry.action in (AuditLogAction.role_create, AuditLogAction.role_update) :
		before = getattr(entry.changes.before, "permissions", None) or discord.Permissions.none()
		after = getattr(entry.changes.after, "permissions", None)
		role_id = getattr(entry.target, "id", None)
		if after and (own_role is None or role_id != own_role.id) and (new := newly_dangerous(before, after)) :
			return Threat.GRANT, f"They gave <@&{role_id}> {', '.join(f'**{humanize_permission(name)}**' for name in new)}."
	return None


def saw(guild: discord.Guild, actor_id: int, threat: Threat, details: str = "") -> None :
	"""Counts something someone did, and responds if it's too much."""
	limit = limit_of(guild.id, threat)
	if not limit or actor_id in (guild.owner_id, getattr(guild.me, "id", None)) :
		return
	key, now = (guild.id, actor_id, threat), time.monotonic()
	if len(_seen) > MANY :
		_clean_up(now)
	times = _seen.setdefault(key, deque())
	times.append(now)
	while times[0] <= now - WINDOW :
		times.popleft()
	if len(times) >= limit :
		del _seen[key]
		spawn(respond(guild, actor_id, threat, len(times), details), "an anti-nuke response")


def _clean_up(now: float) -> None :
	for key in [key for key, times in _seen.items() if times[-1] <= now - WINDOW] :
		del _seen[key]
	for key in [key for key, when in _told.items() if when <= now - QUIET] :
		del _told[key]


def _forget(guild_id: int, actor_id: int) -> None :
	for store in (_seen, _told) :
		for key in [key for key in store if key[:2] == (guild_id, actor_id)] :
			del store[key]


def reset() -> None :
	"""Forgets everything. For tests."""
	_seen.clear()
	_told.clear()


# == Responding ==

async def respond(guild: discord.Guild, actor_id: int, threat: Threat, count: int, details: str = "") -> None :
	"""Does what the server set for this threat, and tells. One response at a time per person."""
	async with _turns.setdefault((guild.id, actor_id), asyncio.Lock()) :
		if actor_id in (guild.owner_id, guild.me.id) :
			return
		response, lines = response_to(guild.id, threat), []
		try :
			if AntiNukeTransactions().is_trusted(guild.id, actor_id) :
				return
		except SQLAlchemyError as e :
			logging.error(f"Anti-nuke: the trusted list of {guild.id} can't be read: {type(e).__name__}")
			response = Response.ALERT
			lines.append("I did nothing, because I couldn't check whether they are trusted.")
		member = await _find(guild, actor_id)
		stripped = Stripped()
		if response != Response.ALERT :
			if member is None :
				lines.append("They aren't in the server anymore, so there was nothing to take away.")
			else :
				stripped = await _strip(guild, member, threat)
				lines += _strip_lines(stripped)
				if await _end_staff_mode(guild, member) :
					lines.append("They were in staff mode; that has ended too.")
				if response == Response.KICK :
					lines.append(await _kick(guild, member, threat))
		# After the roles are gone, so it can't hold that up. It has the channels that were just deleted too, and it comes
		# before panic mode changes any.
		snapshot_id = ServerSnapshots.before_acting(guild, Snapshots.ANTI_NUKE)
		if response == Response.PANIC and Panic.state(guild.id) is None :
			spawn(Panic.on(guild, cause=Lockdown.ANTI_NUKE), "panic mode")
			lines.append("I'm switching panic mode on.")
		if threat != Threat.CHANNEL_DELETE and not ServerSnapshots.recently_deleted(guild) :
			snapshot_id = None  # nothing to restore
		elif snapshot_id is None :
			lines.append("I couldn't save which channels are gone. `/snapshot restore` may have them in an older copy.")
		_tell(guild, actor_id, member, threat, count, details, lines, stripped, snapshot_id)


async def _find(guild: discord.Guild, member_id: int) -> discord.Member | None :
	try :
		return guild.get_member(member_id) or await guild.fetch_member(member_id)
	except DISCORD_ERRORS :
		return None


async def _strip(guild: discord.Guild, member: discord.Member, threat: Threat) -> Stripped :
	"""Takes every role the bot can take. They are saved first, or nothing is taken."""
	mine = [role for role in member.roles if not role.is_default()]
	taken = [role for role in mine if cannot_give(role) is None]
	left = tuple(role for role in mine if role not in taken and is_dangerous(role))
	if not taken :
		return Stripped(left=left)
	try :
		# The Staff mode role isn't saved: giving their roles back must not put them in staff mode.
		row_id = AntiNukeTransactions().quarantine(guild.id, member.id, [
			role.id for role in taken if role.id != StaffMode.role_id(guild.id)], threat)
	except SQLAlchemyError as e :
		logging.error(f"Anti-nuke: the roles of {member.id} in {guild.id} can't be saved: {type(e).__name__}")
		return Stripped(left=tuple(role for role in mine if is_dangerous(role)),
		                problem="I couldn't save which roles they have, so I took none.")
	reason = f"{BOT_NAME} anti-nuke: {WATCHED[threat][1]}"
	try :
		await urgent(member.edit(roles=[role for role in mine if role not in taken], reason=reason))
	except DISCORD_ERRORS as e :
		logging.warning(f"Anti-nuke: the roles of {member.id} in {guild.id} couldn't be taken at once: {type(e).__name__}")
		failed = await urgent(_one_by_one(member, taken, reason))
		left += tuple(role for role in failed if is_dangerous(role))
		taken = [role for role in taken if role not in failed]
	return Stripped(row_id, tuple(taken), left)


async def _end_staff_mode(guild: discord.Guild, member: discord.Member) -> bool :
	from classes.staffmode import Sessions, StrictMode  # they use the alerts and panic mode, which use this module's neighbours
	spawn(StrictMode.undo_by(guild, member.id), "bringing back what staff mode was deleting")
	try :
		return await Sessions.end(guild, member.id, "revoked", "anti-nuke stepped in") is not None
	except SQLAlchemyError as e :
		logging.error(f"Anti-nuke: a staff mode session in {guild.id} couldn't be ended: {type(e).__name__}")
		return False


async def _one_by_one(member: discord.Member, roles: list[discord.Role], reason: str) -> list[discord.Role] :
	"""Takes the roles in separate calls, the dangerous ones first. Returns those that stayed."""
	failed = []
	for role in sorted(roles, key=is_dangerous, reverse=True) :
		try :
			await member.remove_roles(role, reason=reason)
		except DISCORD_ERRORS :
			failed.append(role)
	return failed


def _strip_lines(stripped: Stripped) -> list[str] :
	lines = [stripped.problem] if stripped.problem else []
	if stripped.taken :
		lines.append(f"I took their roles: {_names(stripped.taken)}.")
	elif not stripped.problem :
		lines.append("They have no roles that I can take.")
	if stripped.left :
		lines.append(f"❗ **Act now.** They still have staff permissions through {_names(stripped.left)}, and I can't take "
		             f"that away. Take the role from them, or kick them if it's a bot. To let me do it next time, drag "
		             f"my role above theirs in **Server Settings → Roles**.")
	return lines


async def _kick(guild: discord.Guild, member: discord.Member, threat: Threat) -> str :
	try :
		result = await urgent(open_case(guild, CaseType.KICK, member, f"Anti-nuke: {WATCHED[threat][1].lower()}",
		                                source=CaseSource.SAFETY))
		return f"I kicked them (case #{result.case.number})."
	except (CaseError, TimeoutError) as e :
		return f"❗ I couldn't kick them: {e}"


def _tell(guild: discord.Guild, actor_id: int, member: discord.Member | None, threat: Threat, count: int, details: str,
          lines: list[str], stripped: Stripped, snapshot_id: int | None = None) -> None :
	key, now = (guild.id, actor_id, threat), time.monotonic()
	if not stripped.taken and now - _told.get(key, -QUIET) < QUIET :
		return
	_told[key] = now
	who = f"<@{actor_id}>" + (f" ({safe_name(str(member))})" if member else f" (`{actor_id}`)")
	did = WATCHED[threat][2].format(n=count)
	text = "\n".join([f"🚨 **Anti-nuke:** {who} {did} within {WINDOW // 60} minutes.", *([details] if details else []), *lines])
	LogRouter.post(guild, LogCategory.MODERATION, entries.antinuke(text))
	view = None
	if stripped.row_id is not None or snapshot_id is not None :
		from views.moderation.QuarantineAlert import alert_view  # it uses restore() below

		def view() :
			return alert_view(guild.id, stripped.row_id, snapshot_id)
	Alerts.send(guild, text, view)


def _names(roles) -> str :
	return ", ".join(f"**{safe_name(role.name)}**" for role in roles)


# == Putting the roles back ==

async def restore(guild: discord.Guild, member_id: int, by: discord.Member) -> str :
	"""Gives someone the roles back that anti-nuke took. Returns the reply. Raises AntiNukeError. Whoever asks needs the
	scope `safety.restore`; here is checked that they may hand out these roles."""
	async with _turns.setdefault((guild.id, member_id), asyncio.Lock()) :
		row = AntiNukeTransactions().quarantined(guild.id, member_id)
		if row is None :
			raise AntiNukeError(NO_ROLES)
		if by.id == member_id :
			raise AntiNukeError("Someone else has to give you your roles back.")
		saved = {int(role_id) for role_id in row.roles.split(",") if role_id} - {StaffMode.role_id(guild.id)}
		roles = [role for role in guild.roles if role.id in saved]
		if by.id != guild.owner_id and any(role >= by.top_role for role in roles) :
			raise AntiNukeError("Some of those roles aren't below your own highest role, so the server owner has to do this.")
		member = await _find(guild, member_id)
		if member is None :
			raise AntiNukeError(f"They aren't in the server. I remember which roles they had for {KEPT_DAYS} days after I took "
			                    f"them, so you can do this when they're back.")
		back = [role for role in roles if cannot_give(role) is None and role not in member.roles]
		stuck = [role for role in roles if cannot_give(role) is not None and role not in member.roles]
		if back :
			try :
				await member.add_roles(*back, reason=f"Anti-nuke undone by {by} ({by.id})", atomic=False)
			except DISCORD_ERRORS as e :
				logging.warning(f"Anti-nuke: the roles of {member_id} in {guild.id} couldn't be restored: {type(e).__name__}")
				raise AntiNukeError("Discord didn't let me give the roles back. Check that I have **Manage Roles** and that my "
				                    "role is above them, then try again.") from None
		if stuck :
			AntiNukeTransactions().keep_only(row.id, [role.id for role in stuck])
		else :
			AntiNukeTransactions().release(row.id)
		_forget(guild.id, member_id)
		text = f"<@{member_id}> has their roles back" + (f": {_names(back)}." if back else ".")
		if stuck :
			text += f" I couldn't give {_names(stuck)}: check my own role's place, then do this again."
		if len(roles) < len(saved) :
			text += f" {len(saved) - len(roles)} role(s) no longer exist."
		LogRouter.post(guild, LogCategory.MODERATION, entries.antinuke_restored(by, text))
		return text
