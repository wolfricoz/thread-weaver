"""Scheduled locks: a channel, or every channel in a category, is read-only at set hours (runbook item 13-4).

	LockSchedules.add(guild, channel, time(22), time(7), days={0, 1, 2, 3, 4})     # raises Refused
	failed = await LockSchedules.apply(guild)                                      # does what the clock says now

Nothing is replayed. apply() works out which channels have to be locked at this moment, compares that with the ones that
are, and changes the difference. So a restart, an outage, a clock change or two schedules for one channel need nothing
special. It runs when a schedule's hours begin or end, when the bot starts, and when a schedule or the time zone changes.

- Hours belong to the day they begin on: Friday 22:00 to 07:00 ends on Saturday. Times are the server's own
  (ServerTime.py), and each day's are worked out by themselves, so a clock change can't shift them.
- One timed action per server, for the first moment that anything begins or ends. The next one is booked before the work
  starts. What fails is tried again every RETRY, MAX_TRIES times, and then when the next hours begin or end.
- They lock for a reason of their own (Lockdown.SCHEDULE). A channel that is also locked by hand, by panic mode or by raid
  protection opens when the last of those ends, in any order.
- /unlock opens a channel for the rest of these hours (open_now()). The next hours lock it again.
- `window_day` is the day whose hours are being kept. Hours that have begun run to their end, also when the module is
  switched off or premium ends meanwhile; new ones don't begin then. Without premium the FREE_LIMIT oldest work.

Never await apply() or open_now() in a queued task: they wait for the queue.
"""
import asyncio
import json
import logging
import weakref
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo

import discord

from classes.automation.common import Refused
from classes.kernel import Modules, Scheduler, ServerTime
from classes.kernel.AccessControl import AccessControl
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Overrides import with_inside
from classes.permissions.Writer import Outcome
from classes.safety import Lockdown
from classes.safety.Background import spawn
from classes.safety.Lockdown import SCHEDULE
from classes.support.ClockTimes import describe_days
from classes.utility.LockTexts import announce, names_of
from database.database import LockSchedules
from database.transactions.LockdownTransactions import LockdownTransactions
from database.transactions.LockScheduleTransactions import LockScheduleTransactions

CHECK = "lock_schedule"  # the timed action
FREE_LIMIT = 3
RETRY, MAX_TRIES = timedelta(minutes=5), 12

Channel = discord.abc.GuildChannel
Failed = list[tuple[Channel, str]]

_turns: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()


@dataclass(frozen=True)
class Window :
	"""The hours of one day: from start until end."""
	day: date
	start: datetime
	end: datetime


def _turn(guild_id: int) -> asyncio.Lock :
	return _turns.setdefault(guild_id, asyncio.Lock())


def _now() -> datetime :
	return datetime.now(timezone.utc)


# == When ==

def days_of(row: LockSchedules) -> set[int] :
	return {int(day) for day in row.days.split(",")}


def window(row: LockSchedules, where: tzinfo, now: datetime) -> Window | None :
	"""The hours of this schedule that `now` is in."""
	today = now.astimezone(where).date()
	for day in (today, today - timedelta(days=1)) :
		if day.weekday() not in days_of(row) :
			continue
		last = day if row.unlock_time > row.lock_time else day + timedelta(days=1)
		start, end = (ServerTime.to_utc(datetime.combine(on, at), where)
		              for on, at in ((day, row.lock_time), (last, row.unlock_time)))
		if start <= now < end :
			return Window(day, start, end)
	return None


def _running(guild_id: int, rows: list[LockSchedules], now: datetime) -> dict[int, Window] :
	"""Schedule id -> its hours, for the ones that lock now."""
	where = ServerTime.zone(guild_id)
	found = {row.id : hours for row in rows if (hours := window(row, where, now))}
	return {row.id : found[row.id] for row in rows if row.id in found
	        and (row.window_day == found[row.id].day or is_active(row, rows))}


def is_active(row: LockSchedules, rows: list[LockSchedules]) -> bool :
	"""Whether its next hours will lock. `rows` are all of the server's."""
	return row.enabled and Modules.is_enabled(row.server_id, Modules.UTILITY) and (
			AccessControl().is_premium(row.server_id) or row.id in {one.id for one in rows[:FREE_LIMIT]})


def next_lock(row: LockSchedules) -> datetime :
	return ServerTime.next_time(row.server_id, row.lock_time, days_of(row), _now())


def next_lock_of(guild: discord.Guild, channel_ids: Collection[int]) -> datetime | None :
	"""When a schedule next locks one of these channels."""
	rows = for_guild(guild)
	return min((next_lock(row) for row in rows if is_active(row, rows) and _covers(guild, row) & set(channel_ids)),
	           default=None)


def is_running(row: LockSchedules) -> bool :
	"""Whether its hours are now."""
	return row.id in _running(row.server_id, LockScheduleTransactions().for_server(row.server_id), _now())


def describe(row: LockSchedules) -> str :
	"""When it locks, such as "every day from 22:00 to 07:00"."""
	return f"{describe_days(days_of(row))} from {row.lock_time:%H:%M} to {row.unlock_time:%H:%M}"


# == Which ones ==

def for_guild(guild: discord.Guild) -> list[LockSchedules] :
	"""The server's schedules, oldest first. Those of channels that were deleted go."""
	rows = LockScheduleTransactions().for_server(guild.id)
	if guild.unavailable :  # then the bot has no channels in memory
		return rows
	gone = [row.id for row in rows if guild.get_channel(row.channel_id) is None]
	if gone :
		LockScheduleTransactions().remove(guild.id, gone)
	return [row for row in rows if row.id not in gone]


def _covers(guild: discord.Guild, row: LockSchedules) -> set[int] :
	"""The channels it locks: a category can have other ones than yesterday."""
	target = guild.get_channel(row.channel_id)
	return {channel.id for channel in with_inside([target], True)} if target else set()


def add(guild: discord.Guild, target: Channel, lock_time: time, unlock_time: time, days: Collection[int],
        lock_message: str = "", unlock_message: str = "") -> LockSchedules :
	"""Saves a schedule and books it. Call apply() after it: its hours can be now. Raises Refused."""
	if len(for_guild(guild)) >= FREE_LIMIT and not AccessControl().is_premium(guild.id) :
		raise Refused(f"Free servers can have {FREE_LIMIT} scheduled locks. Premium has no limit.")
	if lock_time == unlock_time and len(set(days)) == 7 :
		raise Refused("That would keep it locked forever. Use `/lock` for that.")
	schedule_id = LockScheduleTransactions().add(guild.id, target.id, lock_time, unlock_time, days, lock_message,
	                                             unlock_message)
	book(guild.id)
	return next(row for row in LockScheduleTransactions().for_server(guild.id) if row.id == schedule_id)


def remove(guild: discord.Guild, row: LockSchedules) -> None :
	"""Call apply() after it: that opens what only this schedule kept locked."""
	LockScheduleTransactions().remove(guild.id, [row.id])
	book(guild.id)


# == Locking and unlocking ==

async def apply(guild: discord.Guild, tries: int = 0) -> Failed | None :
	"""Locks and opens what the schedules say at this moment. Returns the channels that couldn't be done, or None if
	nothing could be done now. Both are tried again."""
	async with _turn(guild.id) :
		if guild.unavailable or guild.me is None :
			book(guild.id, tries, retry=True)
			return None
		try :
			locking, opening = await _reconcile(guild)
		except Exception as e :
			logging.error(f"Scheduled locks in {guild.id} failed, trying again later: {type(e).__name__}")
			book(guild.id, min(tries + 1, MAX_TRIES), retry=True)
			return None
		if (locking or opening) and tries + 1 < MAX_TRIES :
			book(guild.id, tries + 1, retry=True)
		elif locking or opening :
			LogRouter.post(guild, LogCategory.MODERATION, entries.schedule_stuck(locking, opening))
	return locking + opening


async def _reconcile(guild: discord.Guild) -> tuple[Failed, Failed] :
	"""Returns what couldn't be locked, and what couldn't be opened."""
	rows, now = for_guild(guild), _now()
	running = _running(guild.id, rows, now)
	for row in rows :
		if row.id in running and row.window_day != running[row.id].day :
			LockScheduleTransactions().set_window(row.id, running[row.id].day)
			row.window_day, row.opened = running[row.id].day, "[]"
	over = [row for row in rows if row.window_day and row.id not in running]
	covers = {row.id : _covers(guild, row) for row in rows}
	wanted = {channel_id for row in rows if row.id in running for channel_id in covers[row.id] - set(json.loads(row.opened))}

	before = Lockdown.reasons(guild.id)
	mine = {row.channel_id : row.state for row in LockdownTransactions().channels(guild.id) if row.reason == SCHEDULE}
	opening = await _open(guild, set(mine) - wanted)
	# Also the ones that a restart left halfway.
	locking = await _lock(guild, {channel_id for channel_id in wanted if mine.get(channel_id) != Lockdown.LOCKED})

	after, failed = Lockdown.reasons(guild.id), {channel.id for channel, _ in locking}
	_announce(guild, [row for row in rows if row.id in running], covers, "lock_message",
	          {channel_id for channel_id in after if channel_id in wanted and channel_id not in before} - failed)
	_announce(guild, over, covers, "unlock_message", {channel_id for channel_id in mine if channel_id not in after})
	if not opening :
		for row in over :
			LockScheduleTransactions().set_window(row.id, None)
	return locking, opening


async def _lock(guild: discord.Guild, channel_ids: set[int]) -> Failed :
	channels = [channel for channel_id in channel_ids if (channel := guild.get_channel(channel_id))]
	if not channels :
		return []
	return (await Lockdown.lock(guild, SCHEDULE, channels, summary=f"Locked by schedule: {names_of(channels)}",
	                            inside=False)).failed


async def _open(guild: discord.Guild, channel_ids: set[int]) -> Failed :
	if not channel_ids :
		return []
	there = [channel for channel_id in channel_ids if (channel := guild.get_channel(channel_id))]
	return (await Lockdown.unlock(guild, SCHEDULE, map(discord.Object, channel_ids),
	                              summary=f"Opened by schedule: {names_of(there)}", inside=False)).failed


def _announce(guild: discord.Guild, rows: list[LockSchedules], covers: dict[int, set[int]], which: str,
              channel_ids: set[int]) -> None :
	"""Posts each schedule's message in the channels that it changed: one message per channel."""
	for row in rows :
		if text := getattr(row, which) :
			announce(filter(None, map(guild.get_channel, sorted(channel_ids & covers[row.id]))), text)
			channel_ids = channel_ids - covers[row.id]


async def open_now(guild: discord.Guild, channels: Iterable[Channel], run_by: int | None, *, summary: str) -> Outcome :
	"""Opens channels that a schedule keeps locked, for the rest of its hours. Raises LockdownError if nothing was done."""
	channel_ids = {channel.id for channel in channels}
	async with _turn(guild.id) :
		before = {row.id : set(json.loads(row.opened)) for row in for_guild(guild)
		          if row.window_day and _covers(guild, row) & channel_ids}
		for schedule_id, opened in before.items() :
			LockScheduleTransactions().set_opened(schedule_id, opened | channel_ids)
		try :
			return await Lockdown.unlock(guild, SCHEDULE, map(discord.Object, channel_ids), run_by, summary=summary, inside=False)
		except Lockdown.LockdownError :
			for schedule_id, opened in before.items() :
				LockScheduleTransactions().set_opened(schedule_id, opened)
			raise


# == Booking ==

def book(guild_id: int, tries: int = 0, *, retry: bool = False, at: datetime | None = None) -> None :
	"""Books the next moment that something begins or ends, or an earlier one, in place of what was booked."""
	now, where = _now(), ServerTime.zone(guild_id)
	moments = [at] if at else []
	if retry :
		moments.append(now + RETRY)
	# Also of schedules that don't work now: the module or premium can be back by then.
	for row in LockScheduleTransactions().for_server(guild_id) :
		moments.append(ServerTime.next_in_zone(where, row.lock_time, days_of(row), now))
		if hours := window(row, where, now) :
			moments.append(hours.end)
	before = Scheduler.pending(guild_id, CHECK)
	if moments :
		Scheduler.schedule(guild_id, CHECK, min(moments), details={"tries" : tries} if retry else None)
	for action in before :
		Scheduler.cancel_id(action.id)


def register(get_guild: Callable[[int], discord.Guild | None]) -> None :
	"""Tells the scheduler what to do at a booked moment. The cog calls this once."""

	async def due(action: Scheduler.Action) -> None :
		guild, tries = get_guild(action.guild_id), action.details.get("tries", 0)
		book(action.guild_id, tries, retry=guild is None)
		if guild is not None :
			spawn(apply(guild, tries), "scheduled locks")  # not awaited: this runs in the queue

	Scheduler.register(CHECK, due)


def resume(get_guild: Callable[[int], discord.Guild | None]) -> None :
	"""When the bot starts: does what the clock says now, in every server. What was missed isn't done anymore."""
	for guild_id in LockScheduleTransactions().servers(SCHEDULE) :
		guild = get_guild(guild_id)
		book(guild_id, retry=guild is None)
		if guild is not None :
			spawn(apply(guild), "scheduled locks")


def zone_changed(guild_id: int) -> None :
	"""The hours are at other moments now, and they can be running or over. The next minute's check does the work."""
	if LockScheduleTransactions().for_server(guild_id) :
		book(guild_id, at=_now())


if zone_changed not in ServerTime.ON_ZONE_CHANGE :
	ServerTime.ON_ZONE_CHANGE.append(zone_changed)
