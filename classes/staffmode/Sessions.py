"""Staff mode sessions: someone has the Staff mode role from now until a set time (runbook items 17-2 and 17-7).

	row = Sessions.ask(member, 60, "Moving the event channels")     # the request; raises StaffModeError
	await Sessions.begin(guild, row, approved_by)                   # a snapshot of the channels, then the role
	await Sessions.end(guild, member_id, ENDED, "they ended it", by)
	await Sessions.sweep(guild)                                     # everything that isn't as it should be

- The database decides who is in staff mode, not Discord. Whoever has the role without a session loses it: given by hand,
  left over after a crash, or because the module was switched off. The owner hears about it.
- The session and its end are saved before the role is given, so nothing that goes wrong can make it permanent. The end is
  a timed action, and sweep() looks every minute, at the start, and when a member changes: whichever comes first.
- Taking the role goes through the fastlane, and also happens when the database is down.
- One session per member (a unique index). Starting and ending wait for each other per member (_turn).
- A session also ends in panic mode, when the member leaves or loses the staff role they asked with, when anti-nuke took
  their roles, and when someone takes the role off by hand.

Never await begin(), end() or sweep() in a queued task: they wait for the queue themselves.
"""
import asyncio
import logging
import time
import weakref
from datetime import datetime, timedelta, timezone

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Scheduler
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Roles import safe_name
from classes.safety import Alerts, Panic, ServerSnapshots, Snapshots
from classes.safety.Background import queued, spawn, urgent
from classes.staffmode import Role, Settings
from classes.staffmode.Settings import StaffModeError
from database.database import StaffModeSessions
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.StaffModeTransactions import ACTIVE, APPROVED, DENIED, ENDED, EXPIRED, REVOKED, \
	StaffModeTransactions

END_KIND = "staffmode_end"
MIN_REASON, MAX_REASON = 5, 300
# Discord tells a moment later that a role was given or taken. Seconds in which the bot doesn't conclude anything from it.
SETTLE = 60
# Seconds to wait for the audit log to say who gave the role.
WHO = 3
# Seconds before the owner hears again that the role can't be taken from someone.
QUIET = 3600

Member = tuple[int, int]  # server, member
_turns: weakref.WeakValueDictionary[Member, asyncio.Lock] = weakref.WeakValueDictionary()
_running: dict[int, dict[int, StaffModeSessions]] = {}
_took: dict[Member, float] = {}
_told: dict[Member, float] = {}
_givers: dict[Member, tuple[float, int]] = {}


def now() -> datetime :
	return datetime.now(timezone.utc)


def reset() -> None :
	"""Forgets what is in memory, as a restart does. For tests."""
	for store in (_running, _took, _told, _givers) :
		store.clear()


def _turn(guild_id: int, member_id: int) -> asyncio.Lock :
	return _turns.setdefault((guild_id, member_id), asyncio.Lock())


def log(guild: discord.Guild, text: str) -> None :
	LogRouter.post(guild, LogCategory.MODERATION, entries.staff_mode(text))


def quoted(reason: str) -> str :
	"""What someone typed, on one line, without pings or formatting."""
	return safe_name(entries.one_line(reason))


def length(minutes: int) -> str :
	return Settings.DURATIONS.get(minutes, f"{minutes} minutes")


# == Looking ==

def running(guild_id: int) -> dict[int, StaffModeSessions] :
	"""Who is in staff mode: their ID with their session. In memory, because it's asked for every audit log entry."""
	if guild_id not in _running :
		_running[guild_id] = {row.member_id : row for row in StaffModeTransactions().active(guild_id)}
	return _running[guild_id]


def _changed(guild_id: int) -> None :
	_running.pop(guild_id, None)


async def find(guild: discord.Guild, member_id: int) -> discord.Member | None :
	"""The member, or None if they aren't in the server. Raises Discord's error if that isn't certain."""
	if found := guild.get_member(member_id) :
		return found
	try :
		return await guild.fetch_member(member_id)
	except discord.NotFound :
		return None


# == Asking ==

def problem(member: discord.Member) -> str | None :
	"""Why this member can't have staff mode now, or None. Asked with the request, again when it starts, and while it runs."""
	guild = member.guild
	if not Settings.is_on(guild.id) :
		return "Staff mode is off on this server."
	if member.bot or not Settings.requesters(guild.id) & {role.id for role in member.roles} :
		return "You need a staff role that can use staff mode. The server owner chooses which roles can."
	if Panic.state(guild.id) is not None :
		return "Panic mode is on, so nobody can be in staff mode now."
	if member.is_timed_out() or AntiNukeTransactions().quarantined(guild.id, member.id) is not None :
		return "You are timed out, or anti-nuke took your roles. Ask the server owner."
	return None


def _cant_start(guild: discord.Guild) -> str | None :
	if not guild.me.guild_permissions.view_audit_log :
		return "I need **View Audit Log** to see what someone in staff mode deletes. Without that, nobody gets staff mode."
	return Role.problem(guild)


def check_reason(reason: str) -> str :
	reason = " ".join(reason.split())
	if len(reason) < MIN_REASON :
		raise StaffModeError("Say what you need staff mode for.")
	if len(reason) > MAX_REASON :
		raise StaffModeError(f"The reason can be at most {MAX_REASON} characters.")
	return reason


def check_minutes(guild_id: int, minutes: int) -> None :
	if minutes not in Settings.durations(guild_id) :
		raise StaffModeError(f"On this server staff mode can last {length(Settings.maximum(guild_id))} at most.")


def ask(member: discord.Member, minutes: int, reason: str) -> StaffModeSessions :
	"""Saves a request. Nobody has anything yet: begin() starts it. Raises StaffModeError."""
	guild, reason = member.guild, check_reason(reason)
	if member.id == guild.owner_id :
		raise StaffModeError("You own this server, so you don't need staff mode.")
	if why := problem(member) or _cant_start(guild) :
		raise StaffModeError(why)
	check_minutes(guild.id, minutes)
	row = StaffModeTransactions().add(guild.id, member.id, reason, minutes, now())
	if row is None :
		raise StaffModeError("You already are in staff mode, or have a request that is still open.")
	log(guild, f"{member.mention} asked for staff mode for **{length(minutes)}**: {quoted(reason)}")
	return row


# == Starting ==

async def begin(guild: discord.Guild, row: StaffModeSessions, approved_by: int | None = None) -> str :
	"""Starts the session of a request. Returns the reply. Raises StaffModeError: then nobody got anything.

	The request is claimed first, so of two people who approve it at the same time, one starts it."""
	started = now()
	ends = started + timedelta(minutes=row.minutes)
	if not StaffModeTransactions().answer(row.id, ACTIVE, approved_by=approved_by, started_at=started, ends_at=ends) :
		raise StaffModeError("This request was answered already.")
	_changed(guild.id)
	async with _turn(guild.id, row.member_id) :
		try :
			await _give(guild, row.id, row.member_id, ends)
		except Exception as e :
			why = str(e) if isinstance(e, StaffModeError) else "Something went wrong on Discord or in my database."
			if not isinstance(e, StaffModeError) :
				logging.warning(f"Staff mode: session {row.id} in {guild.id} couldn't start: {type(e).__name__}")
			_close(guild.id, row.id, ENDED, None, "it couldn't start")
			await _take_off(guild, row.member_id)
			log(guild, f"The staff mode of <@{row.member_id}> couldn't start. {why}")
			raise StaffModeError(f"Staff mode couldn't start. {why}") from None
	by = f" Approved by <@{approved_by}>." if approved_by else " No approval was needed."
	log(guild, f"<@{row.member_id}> is in staff mode until {discord.utils.format_dt(ends, 't')} "
	           f"({length(row.minutes)}).{by} Reason: {quoted(row.reason)}")
	return f"<@{row.member_id}> is in staff mode. It ends {discord.utils.format_dt(ends, 'R')}."


async def _give(guild: discord.Guild, row_id: int, member_id: int, ends: datetime) -> None :
	"""Checks everything once more, saves the channels, books the end, and gives the role. In this order."""
	member = await find(guild, member_id)
	if member is None :
		raise StaffModeError("They aren't in the server any more.")
	if why := problem(member) or _cant_start(guild) :
		raise StaffModeError(why)
	role = await Role.ready(guild)
	snapshot_id = ServerSnapshots.before_acting(guild, Snapshots.STAFF_MODE)
	if snapshot_id is None :
		raise StaffModeError("I couldn't save the channels first, and without that I can't bring deleted ones back.")
	StaffModeTransactions().change(row_id, snapshot_id=snapshot_id)
	_changed(guild.id)
	Scheduler.schedule(guild.id, END_KIND, ends, target_id=member_id, details={"session" : row_id})
	if member_id not in running(guild.id) :  # ended while this was waiting
		raise StaffModeError("It was ended before it could start.")
	await queued(member.add_roles(role, reason="Staff mode: a request was approved or needed no approval"))


async def extend(guild: discord.Guild, row: StaffModeSessions, approved_by: int | None = None) -> str :
	"""Carries out a request to extend a session. The new end is booked before the old one goes."""
	session = running(guild.id).get(row.member_id)
	if session is None or session.id != row.extends_id :
		StaffModeTransactions().answer(row.id, DENIED, ended_at=now(), end_reason="the session had ended")
		raise StaffModeError("Their staff mode has ended already.")
	most = timedelta(minutes=Settings.maximum(guild.id))
	if session.ends_at + timedelta(minutes=row.minutes) > session.started_at + most :
		StaffModeTransactions().answer(row.id, DENIED, ended_at=now(), end_reason="over the maximum")
		raise StaffModeError(f"Staff mode can last {length(Settings.maximum(guild.id))} at most.")
	if not StaffModeTransactions().answer(row.id, APPROVED, approved_by=approved_by, ended_at=now()) :
		raise StaffModeError("This request was answered already.")
	longer = StaffModeTransactions().lengthen(session.id, row.minutes, now(), most)
	_changed(guild.id)
	if longer is None :
		raise StaffModeError("Their staff mode has ended already.")
	booked = Scheduler.pending(guild.id, END_KIND, row.member_id)
	Scheduler.schedule(guild.id, END_KIND, longer.ends_at, target_id=row.member_id, details={"session" : session.id})
	for action in booked :
		Scheduler.cancel_id(action.id)
	log(guild, f"The staff mode of <@{row.member_id}> was extended by **{length(row.minutes)}**, until "
	           f"{discord.utils.format_dt(longer.ends_at, 't')}"
	           + (f", approved by <@{approved_by}>" if approved_by else "") + f". Reason: {quoted(row.reason)}")
	return f"The staff mode of <@{row.member_id}> now ends {discord.utils.format_dt(longer.ends_at, 'R')}."


# == Ending ==

def _close(guild_id: int, row_id: int, status: str, by: int | None, reason: str) -> StaffModeSessions | None :
	"""Ends it in the database. None if it had ended, or if the database is down: the role is taken either way, and the next
	sweep closes the row."""
	try :
		return StaffModeTransactions().finish(row_id, status, now(), by, reason)
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: session {row_id} in {guild_id} couldn't be closed: {type(e).__name__}")
		return None
	finally :
		_changed(guild_id)


async def end(guild: discord.Guild, member_id: int, status: str, reason: str, by: int | None = None) -> StaffModeSessions | None :
	"""Ends someone's session and takes the role. Returns the session, or None if this didn't end one."""
	row = running(guild.id).get(member_id)
	if row is None :
		return None
	_took[guild.id, member_id] = time.monotonic()
	ended = _close(guild.id, row.id, status, by, reason)
	async with _turn(guild.id, member_id) :
		await _take_off(guild, member_id)
	if ended is None :
		return None
	_after(guild, ended)
	return ended


def _after(guild: discord.Guild, row: StaffModeSessions) -> None :
	"""What comes after the role is gone: this may fail, or wait."""
	try :
		Scheduler.cancel(guild.id, END_KIND, row.member_id)
		if waiting := StaffModeTransactions().pending_extension(row.id) :
			StaffModeTransactions().answer(waiting.id, DENIED, ended_at=now(), end_reason="the session ended")
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: what was planned for session {row.id} is still there: {type(e).__name__}")
	by = f", ended by <@{row.ended_by}>" if row.ended_by and row.ended_by != row.member_id else ""
	log(guild, f"The staff mode of <@{row.member_id}> has ended: {row.end_reason}{by}.")
	Queue().add(tell(guild, row.member_id, f"Your staff mode has ended: {row.end_reason}."), priority=0)


async def tell(guild: discord.Guild, member_id: int, text: str) -> None :
	"""A DM to the member. Queued work. Many people don't take DMs, so failing is normal."""
	try :
		member = await find(guild, member_id)
		if member is not None :
			await member.send(f"**{safe_name(guild.name)}**\n{text}", allowed_mentions=discord.AllowedMentions.none())
	except DISCORD_ERRORS :
		pass


async def _take_off(guild: discord.Guild, member_id: int) -> bool :
	"""Takes the role through the fastlane. The caller has the member's turn. Asks Discord also when the bot's memory says
	they don't have it: that can be a moment behind."""
	role = Role.role(guild)
	_took[guild.id, member_id] = time.monotonic()
	if role is None :
		return True
	try :
		member = await find(guild, member_id)
		if member is None :
			return True
		await urgent(member.remove_roles(role, reason="Staff mode has ended"))
		return True
	except discord.NotFound :
		return True  # they left, or the role was deleted
	except (*DISCORD_ERRORS, TimeoutError) as e :
		logging.error(f"Staff mode: the role can't be taken from {member_id} in {guild.id}: {type(e).__name__}")
		_stuck(guild, member_id)
		return False


def _stuck(guild: discord.Guild, member_id: int) -> None :
	key, moment = (guild.id, member_id), time.monotonic()
	if moment - _told.get(key, -QUIET) < QUIET :
		return
	_told[key] = moment
	Alerts.send(guild, f"❗ **Act now.** The staff mode of <@{member_id}> is over, but I can't take the Staff mode role from "
	                   f"them. Take it off yourself, or delete the role. I keep trying. Check that I have **Manage Roles** and "
	                   f"that my role is above the Staff mode role in **Server Settings → Roles**.")


async def end_on_time(guild: discord.Guild, action: Scheduler.Action) -> None :
	"""The timed action. It comes early when someone has their data removed (/gdpr removal): then the session ends too, and
	its row goes, like their other rows did."""
	row = StaffModeTransactions().get(action.details.get("session", 0))
	if row is None or row.server_id != guild.id or row.status != ACTIVE :
		return
	early = action.run_at < row.ends_at - timedelta(seconds=1) and not _booked(guild.id, row)
	if row.ends_at > now() and not early :
		return  # it was extended
	await end(guild, row.member_id, EXPIRED, "their data was removed" if early else "the time is up")
	if early :
		StaffModeTransactions().delete(row.id)


def _booked(guild_id: int, row: StaffModeSessions) -> bool :
	"""Whether another timed action ends this session at its real end."""
	return any(action.run_at >= row.ends_at - timedelta(seconds=1)
	           for action in Scheduler.pending(guild_id, END_KIND, row.member_id))


# == Checking that Discord and the database agree ==

async def _over(guild: discord.Guild, row: StaffModeSessions) -> tuple[str, str] | None :
	"""Why a session that is still in the database has to end now: its status and the reason."""
	if row.ends_at <= now() :
		return EXPIRED, "the time is up"
	member = await find(guild, row.member_id)
	if member is None :
		return ENDED, "they left the server"
	if not Settings.is_on(guild.id) :
		return REVOKED, "staff mode was switched off"
	if Panic.state(guild.id) is not None :
		return REVOKED, "panic mode is on"
	if problem(member) :
		return REVOKED, "they can no longer use staff mode"
	if row.started_at <= now() - timedelta(seconds=SETTLE) :
		role = Role.role(guild)
		if role is None :
			return ENDED, "the Staff mode role was deleted"
		if role not in member.roles :
			return ENDED, "the role was taken off, or never arrived"
	return None


async def sweep(guild: discord.Guild) -> None :
	"""Ends every session that is over, and takes the role from everyone who has it without one. Runs every minute, also when
	the module is off."""
	if guild.unavailable or guild.me is None :
		return
	for row in list(running(guild.id).values()) :
		try :
			if over := await _over(guild, row) :
				await end(guild, row.member_id, *over)
		except DISCORD_ERRORS as e :
			logging.warning(f"Staff mode: session {row.id} in {guild.id} couldn't be checked: {type(e).__name__}")
	if role := Role.role(guild) :
		for member in list(role.members) :
			if member.id not in running(guild.id) :
				await _unexpected(member)


async def check_member(member: discord.Member) -> None :
	"""For when a member changes or joins: the same as sweep(), for one member."""
	guild, role = member.guild, Role.role(member.guild)
	row = running(guild.id).get(member.id)
	if row is not None :
		if over := await _over(guild, row) :
			await end(guild, member.id, *over)
	elif role is not None and role in member.roles :
		await _unexpected(member)


async def _unexpected(member: discord.Member) -> None :
	"""They have the role without a session. If the bot is taking it off right now, Discord is only a moment behind."""
	guild, key = member.guild, (member.guild.id, member.id)
	async with _turn(*key) :
		if member.id in running(guild.id) :
			return
		recent = time.monotonic() - _took.get(key, -SETTLE) < SETTLE
		if not await _take_off(guild, member.id) :
			return
	spawn(_report(guild, member.id, recent), "reporting a staff mode role")


async def _report(guild: discord.Guild, member_id: int, recent: bool) -> None :
	"""Tells about a role that was taken off, with who gave it. `recent`: the bot had just taken it, so it's only news if
	someone gave it again."""
	await asyncio.sleep(WHO)
	when, giver = _givers.pop((guild.id, member_id), (0, None))
	if giver is None and recent :
		return
	by = f" from <@{giver}>" if giver and time.monotonic() - when < SETTLE else ""
	text = (f"<@{member_id}> had the Staff mode role{by} without a staff mode session, so I took it off. Only "
	        f"`/staffmode request` gives that role.")
	log(guild, f"⚠️ {text}")
	Alerts.send(guild, f"⚠️ **Staff mode:** {text}")


def on_entry(entry: discord.AuditLogEntry) -> None :
	"""From the audit log: remembers who gave someone the role by hand."""
	if entry.action != discord.AuditLogAction.member_role_update or entry.user_id == getattr(entry.guild.me, "id", None) :
		return
	given = {getattr(role, "id", None) for role in getattr(entry.changes.after, "roles", None) or ()}
	member_id = getattr(entry.target, "id", None)
	if member_id and entry.user_id and Settings.role_id(entry.guild.id) in given :
		for key in [key for key, (when, _) in _givers.items() if time.monotonic() - when > SETTLE] :
			del _givers[key]
		_givers[entry.guild.id, member_id] = time.monotonic(), entry.user_id


def on_join(member: discord.Member) -> None :
	"""Someone can come back with the role: some bots give members the roles back that they had."""
	if (role := Role.role(member.guild)) and role in member.roles or member.id in running(member.guild.id) :
		spawn(check_member(member), "the check of a staff mode role")


async def left(guild: discord.Guild, member_id: int) -> None :
	await end(guild, member_id, ENDED, "they left the server")


def register(get_guild) -> None :
	"""Registers the timed end. `get_guild` finds a server by its ID."""

	async def due(action: Scheduler.Action) -> None :
		if guild := get_guild(action.guild_id) :  # otherwise the next sweep ends it
			spawn(end_on_time(guild, action), "ending staff mode")

	Scheduler.register(END_KIND, due)
