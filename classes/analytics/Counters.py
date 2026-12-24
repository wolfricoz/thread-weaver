"""Daily numbers per server, for the weekly digest and later reports (section 09, runbook item 09-1).

Counting something is one line where it happens, in any event, command or task:

	Counters.bump(guild.id, Metric.JOINS)
	Counters.bump(message.guild.id, Metric.MESSAGES, message.channel.id)

A new kind of number is one line in Metric. Reading them back: CounterTransactions(). The tickets are counted by section 07.

- Numbers only: never pass a member's ID. The dimension is what a number is split by: a channel, or an hour of the
  week. Every server is counted, whichever modules it has switched on, so later reports have history.
- People only: what bots and webhooks do doesn't count. A message that automod removed counts as an automod hit, not
  as a message: a spam wave isn't activity.
- Days are in UTC, and the day is the one on which bump() was called.
- bump() only adds to a buffer in memory. tasks/AnalyticsTask.py writes the buffer once a minute, and once more when
  the bot shuts down, so only a crash loses counts: at most a minute of them.
- bump() and flush() are for the bot's own event loop, not for other threads. Neither waits for anything halfway, so
  nothing can be counted while the buffer is being written.
"""
import logging
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum

from database.transactions.CounterTransactions import CounterTransactions


class Metric(StrEnum) :
	"""What is counted. The value is stored, so never change one that is in use."""
	JOINS = "joins"
	LEAVES = "leaves"
	EARLY_LEAVES = "early_leaves"  # within 7 days of joining
	MESSAGES = "messages"  # per channel; a thread or post counts for the channel it's in
	MESSAGE_HOURS = "message_hours"  # per hour of the week, in UTC: 0 is Monday 00:00
	CASES = "cases"  # every kind, also the ones the bot opened itself
	AUTOMOD_HITS = "automod_hits"
	TICKETS_OPENED = "tickets_opened"
	TICKETS_CLOSED = "tickets_closed"
	FORUM_POSTS = "forum_posts"
	SOLVED_POSTS = "solved_posts"
	BOOSTS = "boosts"  # new ones


# (server, day, metric, dimension) -> how often since the last write.
_buffer: dict[tuple[int, date, str, str], int] = {}


def reset() -> None :
	"""Forgets what wasn't written yet. For tests."""
	_buffer.clear()


def _today() -> date :
	return datetime.now(timezone.utc).date()


def hour_of_week() -> int :
	"""The dimension of MESSAGE_HOURS, now."""
	now = datetime.now(timezone.utc)
	return now.weekday() * 24 + now.hour


def bump(server_id: int, metric: Metric, dimension: int | None = None) -> None :
	"""Counts one. Never raises, so counting can't break what is being counted."""
	try :
		key = (int(server_id), _today(), Metric(metric).value, "" if dimension is None else str(int(dimension)))
		_buffer[key] = _buffer.get(key, 0) + 1
	except Exception as e :
		logging.error(f"Could not count {metric!r}: {e}", exc_info=True)


def flush() -> int :
	"""Writes the buffer. Returns how many rows it wrote. Raises if the database can't be reached; nothing was written
	then and the buffer is kept, so the next call writes it."""
	if not _buffer :
		return 0
	unknown = CounterTransactions().add(_buffer)
	left, yesterday = {}, _today() - timedelta(days=1)
	for key, count in _buffer.items() :
		# A server the bot just joined gets its row within the hour. One that was deleted never does.
		if key[0] in unknown and key[1] >= yesterday :
			left[key] = count
	written = sum(key[0] not in unknown for key in _buffer)
	_buffer.clear()
	_buffer.update(left)
	return written
