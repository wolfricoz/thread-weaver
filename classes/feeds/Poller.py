"""Checks the feeds that are due (section 10, item 10-1). tasks/FeedTask.py calls start_due() every minute.

start_due() only starts the checks and returns: each runs on its own, so a slow website holds up nobody else. At most
CHECKS run at once, and PER_WEBSITE for the same website. A feed that is still being checked isn't started again.

What counts as new. A check looks at the newest WINDOW items. New is what wasn't seen before, except:
- on the first check, or the first in more than a day (the feed was paused, the module was off): then everything that's
  there is only marked as seen, so a channel is never flooded with old items;
- an unseen item below everything that was seen: something above it was deleted, and it moved up into view;
- an item dated well before the last check: the website gave its old items new ids;
- for something live: when the last check already saw it live.
At most MAX_POSTS go out per check, the newest ones.

Servers can have FREE_FEEDS feeds, checked every FREE_EVERY; premium servers have more, more often. When premium ends,
the oldest FREE_FEEDS keep going and the others wait. Nothing is stored about that, so they go on when premium returns.
"""
import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from weakref import WeakValueDictionary

import discord

from classes.feeds import Posting
from classes.feeds.SafeFetch import FetchError
from classes.feeds.Source import LIVE, Batch, Item, Source, SourceDown, Wanted
from classes.feeds.sources import SOURCES
from classes.kernel import Modules
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Queue import Queue
from database.database import Feeds
from database.transactions.FeedTransactions import FeedTransactions

FREE_FEEDS, PREMIUM_FEEDS = 5, 50
FREE_EVERY, PREMIUM_EVERY = timedelta(minutes=15), timedelta(minutes=5)
# The task runs every minute, give or take; without this a feed could wait a minute longer.
SLACK = timedelta(seconds=10)
CHECKS, PER_WEBSITE = 20, 2
WINDOW, MAX_POSTS = 20, 5
MAX_FAILURES = 10
AWAY = timedelta(days=1)
OLD = timedelta(days=2)

# The feeds that are being checked now.
_busy: set[int] = set()
_tasks: set[asyncio.Task] = set()


class _Turns :
	"""Limits how many checks run at once, in total and per website."""

	def __init__(self) :
		self.total = asyncio.Semaphore(CHECKS)
		self.websites: WeakValueDictionary[str, asyncio.Semaphore] = WeakValueDictionary()

	def website(self, host: str) -> asyncio.Semaphore :
		turn = self.websites.get(host)
		if turn is None :
			turn = self.websites[host] = asyncio.Semaphore(PER_WEBSITE)
		return turn


_turns = _Turns()


def reset() -> None :
	"""Forgets what is running. For tests."""
	global _turns
	_turns = _Turns()
	_busy.clear()
	_tasks.clear()


# == Which feeds ==

def limit(server_id: int) -> int :
	return PREMIUM_FEEDS if AccessControl().is_premium(server_id) else FREE_FEEDS


def every(server_id: int) -> timedelta :
	return PREMIUM_EVERY if AccessControl().is_premium(server_id) else FREE_EVERY


def over_limit(server_id: int, rows: list[Feeds]) -> set[int] :
	"""The ids of a server's feeds that wait because it has more than it may. `rows` is oldest first."""
	return {row.id for row in [row for row in rows if row.paused is None][limit(server_id) :]}


def due(bot: discord.Client, now: datetime) -> list[tuple[discord.Guild, Feeds]] :
	"""The feeds to check now. Pauses the ones that have nowhere to post."""
	servers, found = defaultdict(list), []
	for row in FeedTransactions().running() :
		servers[row.server_id].append(row)
	for server_id, rows in servers.items() :
		guild = bot.get_guild(server_id)
		if guild is None or guild.unavailable or not Modules.is_enabled(server_id, Modules.FEEDS) :
			continue
		waiting, stopped = over_limit(server_id, rows), set()
		for row in rows :
			source = SOURCES.get(row.source)
			if (row.id in waiting or row.id in _busy or row.channel_id in stopped or source is None or source.problem()
					or row.checked_at is not None and row.checked_at > now - every(server_id) + SLACK) :
				continue
			if stop := Posting.problem(guild, row.channel_id) :
				Posting.pause_channel(guild, row.channel_id, *stop)
				stopped.add(row.channel_id)
				continue
			found.append((guild, row))
	return found


# == Checking ==

def start_due(bot: discord.Client, now: datetime | None = None) -> list[asyncio.Task] :
	"""Starts a check for every feed that's due, and returns them without waiting."""
	now = now or datetime.now(timezone.utc)
	# Feeds with the same address are read once, and sources that allow it read many addresses together.
	same = defaultdict(list)
	for guild, row in due(bot, now) :
		same[row.source, row.address].append((guild, row))
	sources = defaultdict(list)
	for (name, _), feeds in same.items() :
		sources[name].append(feeds)
	started = []
	for name, groups in sources.items() :
		size = SOURCES[name].together
		for start in range(0, len(groups), size) :
			feeds = [feed for group in groups[start : start + size] for feed in group]
			ids = {row.id for _, row in feeds}
			_busy.update(ids)
			task = asyncio.create_task(_check(SOURCES[name], feeds, now))
			_tasks.add(task)  # the event loop itself only keeps a weak reference
			task.add_done_callback(lambda done, ids=ids : (_tasks.discard(done), _busy.difference_update(ids)))
			started.append(task)
	return started


async def _check(source: Source, feeds: list[tuple[discord.Guild, Feeds]], now: datetime) -> None :
	"""Reads the addresses of these feeds and deals with what's there. Never raises."""
	try :
		answers = await _read(source, [row for _, row in feeds])
	except Exception as error :
		if not isinstance(error, FetchError) :
			logging.error(f"Checking feeds {[row.id for _, row in feeds]} failed: {type(error).__name__}", exc_info=True)
			error = FetchError("Something in it is more than I can read.")
		answers = {row.address : error for _, row in feeds}
	for guild, row in feeds :
		await asyncio.sleep(0)  # up to 100 feeds with a few queries each: let the rest of the bot in between
		try :
			answer = answers.get(row.address)
			if isinstance(answer, FetchError) :
				failed(guild, row, answer, now)
			else :
				handle(guild, row, answer, now)
		except Exception as e :  # one feed must not take the others with it
			logging.error(f"Feed {row.id} in {guild.id} failed: {e}", exc_info=True)


async def _read(source: Source, rows: list[Feeds]) -> dict[str, Batch | None] :
	wanted = {}
	for row in rows :
		one = Wanted(row.address, row.etag, row.last_modified)
		# "Has it changed since?" only works if all feeds with this address stopped at the same point.
		wanted[row.address] = one if wanted.get(row.address, one) == one else Wanted(row.address)
	async with _turns.website(source.host(rows[0].address)), _turns.total :
		return await source.read(list(wanted.values()))


def failed(guild: discord.Guild, row: Feeds, error: FetchError, now: datetime) -> None :
	if isinstance(error, SourceDown) :
		FeedTransactions().update(row.id, checked_at=now)
		return
	failures = FeedTransactions().fail(row.id, now)
	if failures >= MAX_FAILURES :
		Posting.pause_failed(guild, row, failures, str(error))


def handle(guild: discord.Guild, row: Feeds, batch: Batch | None, now: datetime) -> None :
	"""Queues what's new, and remembers the rest. New items are only marked as seen when they're posted, and until then the
	etag isn't stored either: if the bot stops before that, the next check finds them again."""
	if batch is None :
		FeedTransactions().update(row.id, checked_at=now, failures=0)
		return
	items = batch.items[:WINDOW]
	fresh = new_items(row, items, now)
	if SOURCES[row.source].live and row.etag == LIVE :
		fresh = []
	fresh = fresh[:MAX_POSTS]
	state = {} if fresh else {"etag" : batch.etag, "last_modified" : batch.last_modified}
	FeedTransactions().remember(row.id, [item.id for item in items if item not in fresh], checked_at=now, failures=0, **state)
	if fresh :
		Queue().add(Posting.post_new(guild, row.id, fresh[: :-1]), priority=0)  # oldest first


def new_items(row: Feeds, items: tuple[Item, ...], now: datetime) -> list[Item] :
	"""The items to post, newest first. See the top of this file."""
	if row.recent_items is None or row.checked_at is None or now - row.checked_at > AWAY :
		return []
	seen = set(json.loads(row.recent_items))
	known = [n for n, item in enumerate(items) if item.id in seen]
	last = known[-1] if known else len(items)
	return [item for n, item in enumerate(items) if n < last and item.id not in seen
	        and (item.time is None or item.time > row.checked_at - OLD)]
