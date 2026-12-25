"""Locks by hand: /lock and /unlock, for a channel or every channel in a category (section 13, runbook item 13-2).

	text = await lock(guild, channel, run_by, until=when, reason="Spam")    # what to tell whoever asked
	text = await unlock(guild, channel, run_by)

Making channels read-only and putting them back exactly is Lockdown.py's work; here is which channels, for how long, and
what is said. Both wait until it's done, so never await them in a queued task. They raise LockdownError if nothing was
done.

How long a lock lasts:
- Every channel has its own end, or none. A timed action per moment has the channels that open then, so it survives a
  restart. It's booked before the first channel is locked: a lock that stops halfway still ends.
- Locking a channel again gives it the new end. Locking a category does that for the category itself; a channel in it that
  was locked already keeps the later of the two ends.
- Unlocking by hand takes the channels out of the timers.
- A channel that can't be opened at its time is tried again every RETRY, MAX_TRIES times. Then the log says so.

A channel that panic mode or raid protection keeps closed too opens when that ends; the answer says so. /unlock also opens
what a schedule locked, until its next hours begin (LockSchedules.py).
"""
import logging
from collections.abc import Callable, Collection
from datetime import datetime, timedelta, timezone

import discord

from classes.automation.common import Refused
from classes.automod import Engine
from classes.kernel import Scheduler
from classes.kernel.StaffScopes import LOCK_CHANNELS, has_scope
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Overrides import with_inside
from classes.permissions.Roles import safe_name
from classes.safety import Lockdown
from classes.safety.Background import spawn
from classes.safety.Lockdown import LOCK, SCHEDULE
from classes.utility import LockSchedules
from classes.utility.LockTexts import Channel, SHOWN, announce, failures, name_of

END = "lock_end"  # the timed action
MIN_TIME, MAX_TIME = timedelta(minutes=1), timedelta(days=365)
RETRY, MAX_TRIES = timedelta(minutes=5), 12
MAX_REASON = 200
MAX_MESSAGE = 1000


# == Who may ==

def may_lock(member: discord.Member, target: Channel | None) -> bool :
	"""Whether they can lock this channel, or every channel in this category."""
	return target is not None and not _closed_to(member, target)


def _closed_to(member: discord.Member, target: Channel) -> list[Channel] :
	return [one for one in with_inside([target], True) if not has_scope(member, LOCK_CHANNELS, one)]


def check_target(member: discord.Member, target: Channel) -> None :
	"""Refuses unless the member has the scope in the channel, and for a category in every channel in it."""
	if closed := _closed_to(member, target) :
		names = ", ".join(one.mention for one in closed[:SHOWN]) + ("…" if len(closed) > SHOWN else "")
		raise Refused(f"You can't lock or unlock {names}. Nothing was changed.")


async def check_messages(member: discord.Member, *texts: str | None) -> None :
	"""Refuses a text that automod wouldn't let the member post themselves."""
	for text in filter(None, texts) :
		if problem := await Engine.text_problem(member, text) :
			raise Refused(f"I can't post that message: {problem[0].lower()}{problem[1 :]}")


# == Locking and unlocking ==

async def lock(guild: discord.Guild, target: Channel, run_by: int | None, *, until: datetime | None = None,
               reason: str = "", message: str = "") -> str :
	"""Makes the channel, or every channel in the category, read-only. `reason` is for the log, `message` is posted."""
	channels, closed = with_inside([target], True), Lockdown.reasons(guild.id)
	old = timers(guild.id)
	ends = {channel.id : until if channel.id == target.id or LOCK not in closed.get(channel.id, ())
	        else _later(old.get(channel.id), until) for channel in channels}
	_set_ends(guild.id, ends)
	summary = f"Locked {name_of(target)}" + (f" (reason: {safe_name(' '.join(reason.split())[:MAX_REASON])})" if reason else "")
	try :
		outcome = await Lockdown.lock(guild, LOCK, channels, run_by, summary=summary)
	except Exception :
		_set_ends(guild.id, {channel.id : old.get(channel.id) for channel in channels})
		raise
	failed = {channel.id for channel, _ in outcome.failed}
	announce([channel for channel in channels if channel.id not in failed and channel.id not in closed], message)
	return _locked_text(guild, target, channels, outcome.failed, until, closed)


async def unlock(guild: discord.Guild, target: Channel, run_by: int | None, message: str = "") -> str :
	"""Opens the channel, or every channel in the category, that was locked by hand or by a schedule."""
	channels = with_inside([target], True)
	Lockdown.adopt(guild, channels)  # a channel made in a locked category can be opened by itself too
	closed = Lockdown.reasons(guild.id)
	mine = [channel for channel in channels if closed.get(channel.id, set()) & {LOCK, SCHEDULE}]
	if not mine :
		return "\n".join([f"{target.mention} isn't locked.", *_still_closed(guild, channels)])
	summary, failed = f"Unlocked {name_of(target)}", []
	scheduled = [channel for channel in mine if SCHEDULE in closed[channel.id]]
	if scheduled :
		failed += (await LockSchedules.open_now(guild, scheduled, run_by, summary=summary)).failed
	by_hand = [channel for channel in mine if LOCK in closed[channel.id]]
	if by_hand :
		failed += (await Lockdown.unlock(guild, LOCK, by_hand, run_by, summary=summary, inside=False)).failed
	left = {channel.id for channel, _ in failed}
	_set_ends(guild.id, {channel.id : None for channel in by_hand if channel.id not in left})
	after = Lockdown.reasons(guild.id)
	opened = [channel for channel in mine if channel.id not in after]
	announce(opened, message)
	lines = []
	if opened :
		some = "" if len(opened) == len(mine) else f" ({len(opened)} of {len(mine)} channels)"
		lines.append(f"🔓 {target.mention} is open again{some}.")
	if scheduled and (again := LockSchedules.next_lock_of(guild, {channel.id for channel in scheduled})) :
		lines.append(f"Its schedule locks it again {discord.utils.format_dt(again, 'f')}.")
	return "\n".join([*lines, *failures(failed, "open"), *_still_closed(guild, channels)])


def _locked_text(guild: discord.Guild, target: Channel, channels: list[Channel], failed: list, until: datetime | None,
                 closed: dict[int, set[str]]) -> str :
	lines = []
	if len(failed) < len(channels) :
		some = f" ({len(channels) - len(failed)} of {len(channels)} channels)" if failed else ""
		lasts = f" until {discord.utils.format_dt(until, 'f')} ({discord.utils.format_dt(until, 'R')})" if until else ""
		lines.append(f"🔒 {target.mention} is locked{lasts}{some}." + ("" if until else " Open it with `/unlock`."))
		if open_still := Lockdown.still_open(guild) :
			lines.append(f"⚠️ Members can still do this, because I don't have the permission myself: {', '.join(open_still)}.")
	if any(closed.get(channel.id, set()) - {LOCK} for channel in channels) :
		lines += _still_closed(guild, channels, (Lockdown.PANIC, Lockdown.RAID, SCHEDULE), "was closed already")
	return "\n".join([*lines, *failures(failed, "lock")])


def _still_closed(guild: discord.Guild, channels: list[Channel],
                  others: Collection[str] = (Lockdown.PANIC, Lockdown.RAID), how: str = "stays closed for now") -> list[str] :
	"""What else keeps these channels closed."""
	closed, lines = Lockdown.reasons(guild.id), []
	for reason in others :
		held = [channel for channel in channels if reason in closed.get(channel.id, ())]
		if held :
			names = ", ".join(channel.mention for channel in held[:SHOWN])
			more = f" and {len(held) - SHOWN} more" if len(held) > SHOWN else ""
			lines.append(f"⚠️ {names}{more} {how}: {Lockdown.NAMES[reason]}.")
	return lines


# == How long ==

def _later(one: datetime | None, other: datetime | None) -> datetime | None :
	"""The later of two ends. None is no end at all."""
	return max(one, other) if one and other else None


def timers(guild_id: int) -> dict[int, datetime] :
	"""When each channel opens by itself. A channel without an end isn't in it."""
	return {channel_id : action.run_at for action in sorted(Scheduler.pending(guild_id, END), key=lambda a : a.id)
	        for channel_id in action.details.get("channels", [])}


def _set_ends(guild_id: int, ends: dict[int, datetime | None]) -> None :
	"""Changes when these channels open; None for never. Doesn't wait anywhere, so two changes can't mix."""
	before = Scheduler.pending(guild_id, END)
	groups: dict[datetime, list[int]] = {}
	for channel_id, when in (timers(guild_id) | ends).items() :
		if when is not None :
			groups.setdefault(when, []).append(channel_id)
	kept = {action.id for action in before if sorted(groups.get(action.run_at, ())) == sorted(action.details["channels"])}
	there = {action.run_at for action in before if action.id in kept}
	# The new ones first: a stop in between leaves a channel with two ends instead of none.
	for when, channel_ids in groups.items() :
		if when not in there and not Scheduler.schedule(guild_id, END, when, details={"channels" : channel_ids}) :
			raise Lockdown.LockdownError("I couldn't save when it has to open again, so nothing was locked.")
	for action in before :
		if action.id not in kept :
			Scheduler.cancel_id(action.id)


def register(get_guild: Callable[[int], discord.Guild | None]) -> None :
	"""Tells the scheduler how to open channels whose time is over. The cog calls this once. It also runs when the module
	is off: a lock must end."""

	async def ended(action: Scheduler.Action) -> None :
		guild = get_guild(action.guild_id)
		if guild is None or guild.unavailable :
			_try_later(action.guild_id, action.details.get("channels", []), action.details.get("tries", 0))
			return
		spawn(_open(guild, action), "opening channels")  # not awaited: this runs in the queue

	Scheduler.register(END, ended)


async def _open(guild: discord.Guild, action: Scheduler.Action) -> None :
	# Locked again in the last moment: then there is a new timer.
	others = {channel_id for other in Scheduler.pending(guild.id, END) if other.id != action.id
	          for channel_id in other.details.get("channels", [])}
	channel_ids = [channel_id for channel_id in action.details.get("channels", []) if channel_id not in others]
	tries = action.details.get("tries", 0) + 1
	try :
		outcome = await Lockdown.unlock(guild, LOCK, map(discord.Object, channel_ids), summary="Unlocked: the time is over",
		                                inside=False)
	except Exception as e :
		logging.error(f"Channels in {guild.id} couldn't be opened, trying again later: {type(e).__name__}")
		_try_later(guild.id, channel_ids, tries)
		return
	if outcome.failed and tries < MAX_TRIES :
		_try_later(guild.id, [channel.id for channel, _ in outcome.failed], tries)
	elif outcome.failed :
		LogRouter.post(guild, LogCategory.MODERATION, entries.lock_stuck(outcome.failed))


def _try_later(guild_id: int, channel_ids: list[int], tries: int) -> None :
	Scheduler.schedule(guild_id, END, datetime.now(timezone.utc) + RETRY, details={"channels" : channel_ids, "tries" : tries})


def why_not_off(guild: discord.Guild) -> str | None :
	"""Why the module can't be switched off now, or None: /unlock is part of it."""
	locked = [channel for channel_id, reasons in Lockdown.reasons(guild.id).items()
	          if LOCK in reasons and (channel := guild.get_channel(channel_id))]
	if not locked :
		return None
	names = ", ".join(channel.mention for channel in locked[:SHOWN]) + ("…" if len(locked) > SHOWN else "")
	return f"These channels are locked: {names}. Open them with `/unlock` first."
