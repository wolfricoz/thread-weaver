"""Temporary permissions: a role, or one permission in one channel, for a number of hours (runbook item 17-9, 14-P6).

	await Temporary.give_role(by, member, role, 4)                         # raises TemporaryError
	grant = Temporary.plan(by, channel, target, "send_messages", True, 4)  # for the preview and confirm button
	Temporary.current(guild)                                               # what is given now
	await Temporary.end(by, action_id)                                     # earlier than planned

- The end is a timed action, saved before anything is given. So a crash can only leave something that ends.
- Ending never gives up: if Discord refuses, it's tried again every hour, and staff see it in the log.
- A permission goes back to what it was before (allowed, denied or neutral), and only if it's still as the bot set it: what
  staff changed since then stays. In a locked channel it waits until the lock ends, because that puts the channel back.
- On a category it also reaches the synced channels in it. Those are written down too, because a channel that stops being
  synced in the meantime keeps a copy of the permission.
- What has ended doesn't come back: not with the roles that anti-nuke gives back, and not when /permissions undo or
  /snapshot restore uses a copy of the channel from that time (without_ended()).
- Someone's /gdpr removal makes the end due at once. For a member, the action's target is the member, so it's found.
- These end also while the Safety module is off.
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel import Scheduler
from classes.kernel.Scheduler import Action
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions import Access, Overrides
from classes.permissions.Overrides import ChannelOverrides, Override, ROLE, Target, bits
from classes.permissions.Roles import cannot_give, outranks, role_problem, safe_name
from classes.permissions.Writer import ChangeRefused, Outcome, PermissionWriter, TEMPORARY, change
from classes.safety import Lockdown, ServerSnapshots
from classes.safety.Background import queued, spawn
from classes.staffmode import Settings as StaffMode
from classes.support.PermissionNotice import humanize_permission
from classes.support.RetentionPolicy import SNAPSHOT_RETENTION_DAYS
from database.exceptions.CommitError import CommitError
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.RestoredChannelTransactions import RestoredChannelTransactions

ROLE_KIND, CHANNEL_KIND, ENDED_KIND = "temporary_role", "temporary_permission", "temporary_ended"
END_WRITE = "temporary end"
MAX_HOURS = 720
RETRY, SOON = timedelta(hours=1), timedelta(minutes=5)
ALLOW, DENY, NEUTRAL = "allow", "deny", "neutral"
# Permissions that mean something in a channel. Administrator isn't one of them.
PERMISSIONS = tuple(Overrides.names_of(discord.Permissions.all_channel().value))


class TemporaryError(Exception) :
	"""Why nothing was given or ended. The message is for whoever asked."""


class _Locked(Exception) :
	"""The channel is locked, so its permissions can't be changed now."""


def _now() -> datetime :
	return datetime.now(timezone.utc)


def _log(guild: discord.Guild, text: str) -> None :
	LogRouter.post(guild, LogCategory.MODERATION, entries.temporary(text))


# == Looking ==

def current(guild: discord.Guild) -> list[Action] :
	"""Everything temporary that is given now, the first to end first."""
	return sorted((action for kind in (ROLE_KIND, CHANNEL_KIND) for action in Scheduler.pending(guild.id, kind)),
	              key=lambda action : action.run_at)


def describe(action: Action) -> str :
	"""One grant in words, with mentions."""
	details = action.details
	if action.kind == ROLE_KIND :
		return f"<@{action.target_id}> has <@&{details['role']}>"
	who = f"<@&{action.target_id}>" if details["type"] == ROLE else f"<@{action.target_id}>"
	state = "allowed" if details["allow"] else "denied"
	return f"{who}: **{humanize_permission(details['permission'])}** {state} in <#{details['channel']}>"


def _length(hours: int) -> timedelta :
	if not 1 <= hours <= MAX_HOURS :
		raise TemporaryError(f"Pick 1 to {MAX_HOURS} hours.")
	return timedelta(hours=hours)


# == Roles ==

def _role_refusal(by: discord.Member, role: discord.Role) -> str | None :
	"""Why this person can't hand out or take back this role: the same as Discord would say to them."""
	if by.id != by.guild.owner_id and not by.guild_permissions.manage_roles :
		return "You need the **Manage Roles** permission to give a role or take it back."
	if not outranks(by, role) :
		return f"**{safe_name(role.name)}** isn't below your own highest role, so you can't give it or take it back."
	return None


async def give_role(by: discord.Member, member: discord.Member, role: discord.Role, hours: int) -> str :
	"""Gives a role that comes off by itself. Returns the reply. Waits for the queue."""
	guild, ends = by.guild, _now() + _length(hours)
	if why := _role_refusal(by, role) or role_problem(role) :
		raise TemporaryError(why)
	if role in member.roles :
		raise TemporaryError(f"{member.mention} has {role.mention} already, so it wouldn't be temporary.")
	if AntiNukeTransactions().quarantined(guild.id, member.id) is not None :
		raise TemporaryError(f"Anti-nuke took the roles of {member.mention}. Give those back first.")
	if any(action.details["role"] == role.id for action in Scheduler.pending(guild.id, ROLE_KIND, member.id)) :
		raise TemporaryError(f"{member.mention} was given {role.mention} temporarily already. End that first.")
	details = {"role" : role.id, "by" : by.id}
	action_id = Scheduler.schedule(guild.id, ROLE_KIND, ends, member.id, details)
	try :
		await queued(member.add_roles(role, reason=f"Temporary role for {hours} hours, by {by.id}"))
	except (*DISCORD_ERRORS, TimeoutError) as e :
		# Discord can have given it and only failed to say so. Then the end takes it off, within a minute.
		Scheduler.schedule(guild.id, ROLE_KIND, _now(), member.id, details)
		Scheduler.cancel_id(action_id)
		logging.warning(f"Temporary role {role.id} in {guild.id} couldn't be given: {type(e).__name__}")
		raise TemporaryError(f"Discord didn't let me give {role.mention}, so nothing was given.") from None
	until = discord.utils.format_dt(ends, "f")
	_log(guild, f"{by.mention} gave {member.mention} the role {role.mention} until {until}.")
	return f"{member.mention} has {role.mention} until {until}. Then I take it off."


async def _end_role(guild: discord.Guild, action: Action) -> str | None :
	"""Takes the role off. Returns why that failed, or None. Queued work."""
	role = guild.get_role(action.details["role"])
	if role is None :
		return None
	_forget_saved(guild.id, action.target_id, role.id)
	if why := cannot_give(role) :
		return why
	try :
		member = guild.get_member(action.target_id) or await guild.fetch_member(action.target_id)
		await member.remove_roles(role, reason="A temporary role has ended")
	except discord.NotFound :
		return None  # they left
	except DISCORD_ERRORS as e :
		return f"Discord answered with an error ({getattr(e, 'status', type(e).__name__)})."
	return None


def _forget_saved(guild_id: int, member_id: int, role_id: int) -> None :
	"""Anti-nuke may have taken it with their other roles. It must not be given back after it ended."""
	row = AntiNukeTransactions().quarantined(guild_id, member_id)
	saved = [int(saved_id) for saved_id in row.roles.split(",") if saved_id] if row else []
	if role_id in saved :
		AntiNukeTransactions().keep_only(row.id, [saved_id for saved_id in saved if saved_id != role_id])


# == One permission in one channel ==

def _state(override: Override, bit: int) -> str :
	return ALLOW if override.allow & bit else DENY if override.deny & bit else NEUTRAL


def _with(override: Override, bit: int, state: str) -> Override :
	return override.merge(**{state : bit})


def _set_to(details: dict) -> str :
	return ALLOW if details["allow"] else DENY


@dataclass(frozen=True)
class Grant :
	"""A planned temporary permission: the writer that gives it, and what to do on confirm."""
	writer: PermissionWriter
	note: str
	book: Callable[[], str | None]
	finished: Callable[[Outcome], None]


def plan(by: discord.Member, channel: discord.abc.GuildChannel, target: discord.Role | discord.Member, permission: str,
         allow: bool, hours: int) -> Grant :
	"""Plans it. Who may do this is asked by views/permissions/ConfirmChange.propose(), before the preview and on confirm."""
	guild, length = by.guild, _length(hours)
	if permission not in PERMISSIONS :
		raise TemporaryError("Pick a permission from the list.")
	if isinstance(target, discord.Role) and (why := StaffMode.reserved(target)) :
		raise TemporaryError(f"**{safe_name(target.name)}** can't be used here: {why}.")
	who, bit, wanted = Target.of(target), bits(permission), ALLOW if allow else DENY
	before = Overrides.read(channel).get(who, Override())
	named = f"**{humanize_permission(permission)}**"
	if _state(before, bit) == wanted :
		raise TemporaryError(f"{named} is {'allowed' if allow else 'denied'} there already, so it wouldn't be temporary.")
	if _given(guild, channel, who, permission) :
		raise TemporaryError(f"{named} is temporary there already. End that first.")
	summary = (f"{'Allowed' if allow else 'Denied'} {humanize_permission(permission)} for {safe_name(target.name)} in "
	           f"#{safe_name(channel.name)} for {hours} hour{'' if hours == 1 else 's'}")
	writer = PermissionWriter(guild, [change(channel, who, _with(before, bit, wanted))], TEMPORARY, by.id, summary)
	booked: list[int] = []

	def book() -> str | None :
		"""On confirm, before the change: books its end. Returns why it can't be done any more."""
		if _given(guild, channel, who, permission) :
			return "This was given already."
		start = _now()
		booked.append(Scheduler.schedule(guild.id, CHANNEL_KIND, start + length, who.id, {
			"channel" : channel.id, "inside" : [child.id for child in _followers(channel)],
			"type" : who.kind, "permission" : permission, "allow" : allow,
			"before" : _state(before, bit), "by" : by.id, "from" : start.timestamp(), "until" : (start + length).timestamp()}))
		return None

	def finished(outcome: Outcome) -> None :
		"""If it failed, the end comes now: it takes back what may have arrived after all, and otherwise does nothing."""
		for action in Scheduler.pending(guild.id, CHANNEL_KIND, who.id) if outcome.failed else () :
			if action.id in booked :
				Scheduler.schedule(guild.id, CHANNEL_KIND, _now(), who.id, action.details)
				Scheduler.cancel_id(action.id)

	return Grant(writer, f"⏳ It ends by itself {discord.utils.format_dt(_now() + length, 'R')}: then it's "
	                     f"{'allowed' if _state(before, bit) == ALLOW else 'denied' if _state(before, bit) == DENY else NEUTRAL} "
	                     f"again. `/permissions temporary end` ends it earlier.", book, finished)


def _given(guild: discord.Guild, channel: discord.abc.GuildChannel, who: Target, permission: str) -> bool :
	"""Whether this is temporary already. One that staff changed since, or that never arrived, doesn't count."""
	return any((action.details["channel"], action.details["type"], action.details["permission"]) == (
		channel.id, who.kind, permission) and _back(guild, action, None) is not None
	           for action in Scheduler.pending(guild.id, CHANNEL_KIND, who.id))


def _channel(guild: discord.Guild, channel_id: int) -> discord.abc.GuildChannel | None :
	"""The channel, also when it was deleted and restored since."""
	if found := guild.get_channel(channel_id) :
		return found
	restored = RestoredChannelTransactions().for_server(guild.id)
	return guild.get_channel(ServerSnapshots.now_at(guild, channel_id, restored) or 0)


def _followers(channel: discord.abc.GuildChannel) -> list[discord.abc.GuildChannel] :
	return Overrides.followers(channel) if isinstance(channel, discord.CategoryChannel) else []


def _reached(guild: discord.Guild, details: dict) -> list[discord.abc.GuildChannel] :
	"""The channels that got the permission and still exist, the picked one first."""
	return [found for channel_id in (details["channel"], *details["inside"]) if (found := _channel(guild, channel_id))]


def _back(guild: discord.Guild, action: Action, run_by: int | None) -> PermissionWriter | None :
	"""The change that takes a permission back. None if there is nothing to take back. Where staff changed it since, it
	stays. Channels that are still synced follow their category, so they aren't changed themselves."""
	details, who, changes, following = action.details, Target(action.details["type"], action.target_id), [], set()
	bit = bits(details["permission"])
	for channel in _reached(guild, details) :
		now = Overrides.read(channel).get(who, Override())
		if channel.id not in following and _state(now, bit) == _set_to(details) :
			changes.append(change(channel, who, _with(now, bit, details["before"])))
			following |= {child.id for child in _followers(channel)}
	if not changes :
		return None
	return PermissionWriter(guild, changes, END_WRITE, run_by, f"Ended a temporary {humanize_permission(details['permission'])}")


async def _end_permission(guild: discord.Guild, action: Action, run_by: int | None = None) -> str | None :
	"""Takes the permission back. Returns why that failed, or None. Raises _Locked. Waits for the queue, so never in a
	queued task."""
	# First of all: a lock hides what the bot set, and brings it back when it ends.
	reached = _reached(guild, action.details)
	if why := Lockdown.refusal(guild.id, [found for channel in reached for found in (channel, *_followers(channel))]) :
		raise _Locked(why)
	writer = _back(guild, action, run_by)
	if writer is not None :
		try :
			outcome = await writer.start().wait()
		except ChangeRefused as refused :
			return refused.problems[0].reason
		except CommitError :
			return "I couldn't save the state before it."
		if outcome.failed :
			return outcome.failed[0][1]
	_remember(guild, action)
	return None


# == What has ended stays ended ==

def _remember(guild: discord.Guild, action: Action) -> None :
	"""Keeps what ended for as long as there are copies of the channel from that time. Not when it came early because
	someone had their data removed (/gdpr): end() says so when a person ended it."""
	now = _now().timestamp()
	if now < action.details["until"] - 60 and "ended" not in action.details :
		return
	# With the IDs that restored channels have now, for copies from after that.
	details = action.details
	channels = {details["channel"], *details["inside"], *(channel.id for channel in _reached(guild, details))}
	Scheduler.schedule(guild.id, ENDED_KIND, _now() + timedelta(days=SNAPSHOT_RETENTION_DAYS + 1), action.target_id,
	                   {**details, "channels" : sorted(channels), "ended" : now})


def without_ended(guild_id: int, channel_id: int, saved: ChannelOverrides, taken_at: datetime) -> ChannelOverrides :
	"""A saved copy of a channel's permissions, without the temporary ones in it that ended since."""
	found = dict(saved)
	for action in Scheduler.pending(guild_id, ENDED_KIND) :
		details, who = action.details, Target(action.details["type"], action.target_id)
		if channel_id not in details["channels"] or not details["from"] <= taken_at.timestamp() <= details["ended"] :
			continue
		override, bit = found.get(who, Override()), bits(details["permission"])
		if _state(override, bit) == _set_to(details) :
			found[who] = _with(override, bit, details["before"])
	return found


# == Ending ==

async def end(by: discord.Member, action_id: int) -> str :
	"""Ends one earlier than planned. Returns the reply. Raises TemporaryError."""
	guild = by.guild
	action = next((found for found in current(guild) if found.id == action_id), None)
	if action is None :
		raise TemporaryError("That isn't temporary any more. `/permissions temporary list` shows what is.")
	if action.kind == ROLE_KIND :
		role = guild.get_role(action.details["role"])
		if role is not None and (why := _role_refusal(by, role)) :
			raise TemporaryError(why)
		why = await queued(_end_role(guild, action))
	else :
		writer = _back(guild, action, by.id)
		if why := Access.refusal(by, writer) if writer else Access.outside(by, _reached(guild, action.details)) :
			raise TemporaryError(why)
		try :
			why = await _end_permission(guild, replace(action, details={**action.details, "ended" : 0}), by.id)
		except _Locked as locked :
			raise TemporaryError(str(locked)) from None
	if why :
		raise TemporaryError(f"I couldn't end it: {why}")
	Scheduler.cancel_id(action.id)
	_log(guild, f"{by.mention} ended something temporary: {describe(action)}.")
	return "It has ended."


def _again(action: Action, after: timedelta, tries: int) -> int :
	return Scheduler.schedule(action.guild_id, action.kind, _now() + after, action.target_id,
	                          {**action.details, "tries" : tries})


def _failed(guild: discord.Guild, action: Action, why: str) -> None :
	"""Only the first time: it can go on for days."""
	if not action.details.get("tries") :
		_log(guild, f"⚠️ I can't take back something temporary, and will keep trying: {describe(action)}. {why}")


def register(get_guild: Callable[[int], discord.Guild | None]) -> None :
	"""Registers the ends. `get_guild` finds a server by its ID."""

	def find(action: Action) -> discord.Guild | None :
		"""The server. While Discord doesn't give it, the end waits: it must not be lost."""
		guild = get_guild(action.guild_id)
		if guild is not None and not guild.unavailable and guild.me is not None :
			return guild
		_again(action, SOON, action.details.get("tries", 0))
		return None

	async def role_due(action: Action) -> None :
		if guild := find(action) :
			# Booked first: if the bot stops halfway, it's done again.
			retry = _again(action, RETRY, action.details.get("tries", 0) + 1)
			if why := await _end_role(guild, action) :
				_failed(guild, action, why)
				return
			Scheduler.cancel_id(retry)
			_log(guild, f"The role <@&{action.details['role']}> of <@{action.target_id}> was temporary, and has ended.")

	async def permission_due(action: Action) -> None :
		if guild := find(action) :
			retry = _again(action, SOON, action.details.get("tries", 0))
			spawn(end_permission(guild, action, retry), "ending a temporary permission")

	async def end_permission(guild: discord.Guild, action: Action, retry: int) -> None :
		try :
			why = await _end_permission(guild, action)
		except _Locked :
			return  # tried again in a few minutes
		if why :
			_again(action, RETRY, action.details.get("tries", 0) + 1)
			_failed(guild, action, why)
		Scheduler.cancel_id(retry)

	async def forgotten(_action: Action) -> None :
		"""The copies of the channel from that time are gone, so this can go too."""

	Scheduler.register(ROLE_KIND, role_due)
	Scheduler.register(CHANNEL_KIND, permission_due)
	Scheduler.register(ENDED_KIND, forgotten)
