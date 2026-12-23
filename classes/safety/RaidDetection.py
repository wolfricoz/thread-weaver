"""Raid detection: many accounts that join, or write, at once (section 03, runbook item 03-10).

on_join() and on_message() count per server, in memory. Too many joins within RAID_JOIN_SECONDS, or messages within
MESSAGE_SECONDS, start raid protection:

- the chosen channels are locked and the invites paused (Lockdown.py, as "raid");
- members who joined just before or during the raid and write something are timed out, as a case, once each;
- staff and the owner get an alert; and panic mode goes on too, if staff chose that.

Never a ban: raiders can be banned with Banwatch's /mass_ban. It ends after a quiet period, or with /raid end. The end is a
timed action, so it also comes after a restart. Which members were timed out is only remembered until it ends.

It is off until staff switch it on (/raid switch). Both functions run for every join and message: no database, no waiting.
"""
import logging
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel import Modules, Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation.Cases import CaseError, queue_case
from classes.permissions.Dangerous import dangerous_in
from classes.safety import Alerts, Lockdown, Panic, Settings
from classes.safety.Background import spawn
from classes.safety.Lockdown import LockdownError, RAID, RAID_DETECTION
from data.enums.Cases import CaseSource, CaseType
from resources.configs.ConfigMapping import ConfigMapping

END = "raid_end"  # the timed action
# The numbers staff can change: key -> (default, lowest, highest). 0 switches off the joins, messages or timeouts.
NUMBERS = {
	ConfigMapping.RAID_JOINS           : (10, 0, 500),
	ConfigMapping.RAID_JOIN_SECONDS    : (30, 5, 600),
	ConfigMapping.RAID_MESSAGES        : (100, 0, 1000),
	ConfigMapping.RAID_TIMEOUT_MINUTES : (60, 0, 1440),
	ConfigMapping.RAID_QUIET_MINUTES   : (10, 1, 1440),
}
MESSAGE_SECONDS = 10
# Who joined this long before the raid counts as one of its new members.
NEW = timedelta(hours=1)
MAX_CHANNELS = 50
# How often to try to time out the same member.
TRIES = 3
RETRY = timedelta(minutes=5)


@dataclass
class Raid :
	"""A raid that is going on."""
	since: datetime  # members who joined after this are new
	last: float = field(default_factory=time.monotonic)
	handled: set[int] = field(default_factory=set)
	refused: Counter = field(default_factory=Counter)
	timed_out: int = 0


_raids: dict[int, Raid] = {}
_joins: dict[int, deque[float]] = {}
_messages: dict[int, deque[float]] = {}


# == Settings ==

def is_on(guild_id: int) -> bool :
	return Modules.is_enabled(guild_id, Modules.SAFETY) and Settings.switched_on(guild_id, ConfigMapping.RAID_ENABLED)


def number(guild_id: int, key: str) -> int :
	default, lowest, highest = NUMBERS[key]
	return max(lowest, min(highest, Settings.number(guild_id, key, default)))


def channels(guild: discord.Guild) -> list[discord.abc.GuildChannel] :
	"""The channels to lock in a raid, without the ones that are gone."""
	return [channel for channel_id in sorted(ConfigData().get_id_list(guild.id, ConfigMapping.RAID_CHANNELS))
	        if (channel := guild.get_channel(channel_id))]


def is_going_on(guild_id: int) -> bool :
	return guild_id in _raids


# == Watching ==

def on_join(member: discord.Member) -> None :
	"""For listeners/MemberJoins.py."""
	guild = member.guild
	if member.bot or not is_on(guild.id) :
		return
	too_many = _too_many(_joins, guild.id, number(guild.id, ConfigMapping.RAID_JOINS),
	                     number(guild.id, ConfigMapping.RAID_JOIN_SECONDS))
	if raid := _raids.get(guild.id) :
		raid.last = time.monotonic()
	elif too_many :
		_begin(guild, f"{len(_joins[guild.id])} members joined within {number(guild.id, ConfigMapping.RAID_JOIN_SECONDS)} "
		              f"seconds")


def on_message(message: discord.Message) -> None :
	"""For listeners/RaidMessages.py. Only looks at who wrote it and when, never at the text."""
	guild, author = message.guild, message.author
	if guild is None or author.bot or message.webhook_id or not is_on(guild.id) :
		return
	too_many = _too_many(_messages, guild.id, number(guild.id, ConfigMapping.RAID_MESSAGES), MESSAGE_SECONDS)
	raid = _raids.get(guild.id)
	if raid is None and too_many :
		raid = _begin(guild, f"{len(_messages[guild.id])} messages were posted within {MESSAGE_SECONDS} seconds")
	if raid is None :
		return
	new = _is_new(author, raid)
	if too_many or new :
		raid.last = time.monotonic()
	if new and author.id not in raid.handled and number(guild.id, ConfigMapping.RAID_TIMEOUT_MINUTES) :
		raid.handled.add(author.id)
		spawn(_time_out(author, raid), "timing out a raider")


def _too_many(store: dict[int, deque[float]], guild_id: int, limit: int, seconds: int) -> bool :
	"""Counts one. True if this makes `limit` of them within `seconds`."""
	if not limit :
		return False
	times = store.get(guild_id)
	if times is None or times.maxlen != limit :
		times = store[guild_id] = deque(times or (), maxlen=limit)
	now = time.monotonic()
	times.append(now)
	return len(times) == limit and now - times[0] <= seconds


def _is_new(member: discord.Member | discord.User, raid: Raid) -> bool :
	"""Joined shortly before or during the raid, and isn't staff. Unknown: no."""
	return isinstance(member, discord.Member) and member.joined_at is not None and member.joined_at >= raid.since \
		and member.id != member.guild.owner_id and not dangerous_in(member.guild_permissions)


async def _time_out(member: discord.Member, raid: Raid) -> None :
	minutes = number(member.guild.id, ConfigMapping.RAID_TIMEOUT_MINUTES)
	try :
		# No DM: messaging many strangers at once is what gets a bot flagged as a spammer.
		await queue_case(member.guild, CaseType.TIMEOUT, member, "Posted during a raid just after joining",
		                 source=CaseSource.SAFETY, duration=timedelta(minutes=minutes), tell=False)
		raid.timed_out += 1
	except CaseError as e :
		logging.warning(f"A raider in {member.guild.id} wasn't timed out: {type(e).__name__}")
		raid.refused[member.id] += 1
		if raid.refused[member.id] < TRIES :
			raid.handled.discard(member.id)


# == Starting and ending ==

def _begin(guild: discord.Guild, what: str) -> Raid :
	"""Marks the raid at once, so the next join or message doesn't start it again. The rest runs on its own."""
	raid = _raids[guild.id] = Raid(datetime.now(timezone.utc) - NEW)
	spawn(_protect(guild, what), "raid protection")
	return raid


async def _protect(guild: discord.Guild, what: str) -> None :
	try :
		_book_end(guild.id, _quiet(guild.id))
	except Exception as e :
		logging.error(f"The end of a raid in {guild.id} can't be booked: {type(e).__name__}")
	try :
		lines = [(await _lock(guild)).text if channels(guild) else await _only_invites(guild)]
	except LockdownError as e :
		lines = [f"⚠️ {e}"]
	if not channels(guild) :
		lines.append("No channels are locked: pick them with `/raid channel`.")
	if Settings.switched_on(guild.id, ConfigMapping.RAID_PANIC) and Panic.state(guild.id) is None :
		spawn(Panic.on(guild, cause=RAID_DETECTION), "panic mode")
		lines.append("I'm switching panic mode on too. That one ends with `/panic off`.")
	if minutes := number(guild.id, ConfigMapping.RAID_TIMEOUT_MINUTES) :
		lines.append(f"New members who write something get a timeout of {minutes} minutes.")
	quiet = number(guild.id, ConfigMapping.RAID_QUIET_MINUTES)
	text = "\n".join([f"🚨 **This looks like a raid:** {what}.", *lines,
	                  f"It ends after {quiet} quiet minutes, or with `/raid end`."])
	LogRouter.post(guild, LogCategory.MODERATION, entries.raid(text))
	Alerts.send(guild, text)


async def _lock(guild: discord.Guild) -> Lockdown.Emergency :
	return await Lockdown.start(guild, RAID, channels(guild), cause=RAID_DETECTION, summary="Raid protection")


async def _only_invites(guild: discord.Guild) -> str :
	started = await _lock(guild)
	return f"⚠️ {started.invites}" if started.invites else "The invites are paused."


async def end(guild: discord.Guild, run_by: int | None = None) -> str | None :
	"""Ends raid protection and puts the channels and invites back. Returns the report, or None if there was no raid.
	Raises LockdownError if nothing could be put back now. Never await this in a queued task."""
	stopped = await Lockdown.stop(guild, RAID, run_by, summary="Raid protection ended")
	raid = _raids.pop(guild.id, None)
	_joins.pop(guild.id, None)
	_messages.pop(guild.id, None)
	Scheduler.cancel(guild.id, END)
	if stopped is None and raid is None :
		return None
	lines = []
	if stopped is not None and (stopped.outcome.total or stopped.invites) :
		lines.append(stopped.text)
	if stopped is not None and not stopped.complete :
		lines.append("Not everything is back yet. Fix the problem, then run `/raid end` again.")
	if raid and raid.timed_out :
		lines.append(f"{raid.timed_out} new member(s) were timed out.")
	if Panic.state(guild.id) is not None :
		lines.append("Panic mode is still on. End it with `/panic off`.")
	who = f"by <@{run_by}>" if run_by else "after a quiet period"
	text = "\n".join([f"🔓 **Raid protection ended** {who}.", *lines])
	LogRouter.post(guild, LogCategory.MODERATION, entries.raid(text))
	if run_by is None or not (stopped is None or stopped.complete) :
		Alerts.send(guild, text)
	return text


def _quiet(guild_id: int) -> timedelta :
	return timedelta(minutes=number(guild_id, ConfigMapping.RAID_QUIET_MINUTES))


def _book_end(guild_id: int, after: timedelta) -> None :
	Scheduler.cancel(guild_id, END)
	Scheduler.schedule(guild_id, END, datetime.now(timezone.utc) + after)


def register(get_guild) -> None :
	"""Tells the scheduler how to end raid protection. The cog calls this once."""

	async def quiet_over(action: Scheduler.Action) -> None :
		guild, raid = get_guild(action.guild_id), _raids.get(action.guild_id)
		left = _quiet(action.guild_id) - timedelta(seconds=time.monotonic() - raid.last) if raid else timedelta()
		if guild is None or guild.unavailable :
			Scheduler.schedule(action.guild_id, END, datetime.now(timezone.utc) + RETRY)
		elif left > timedelta(seconds=1) :
			Scheduler.schedule(action.guild_id, END, datetime.now(timezone.utc) + left)
		else :
			spawn(_end_or_retry(guild), "ending raid protection")  # not awaited: this runs in the queue

	Scheduler.register(END, quiet_over)


async def _end_or_retry(guild: discord.Guild) -> None :
	try :
		await end(guild)
	except Exception as e :
		logging.error(f"Raid protection in {guild.id} couldn't end, trying again later: {type(e).__name__}")
		_book_end(guild.id, RETRY)


async def resume(guild: discord.Guild) -> None :
	"""After a restart: a raid that was on goes on, with a new quiet period."""
	row = Lockdown.get(guild.id, RAID)
	if row is None or row.state == Lockdown.ENDING or guild.id in _raids :
		return
	_raids[guild.id] = Raid(row.started_at - NEW)
	_book_end(guild.id, _quiet(guild.id))


def reset() -> None :
	"""Forgets everything. For tests."""
	for store in (_raids, _joins, _messages) :
		store.clear()


Lockdown.on_restart(RAID, _lock)
