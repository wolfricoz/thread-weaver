"""Timed actions: one table of actions due at a time, checked every minute, so timers survive a restart.

A feature registers a handler per kind once (at import or in its cog's __init__), then schedules actions:

    Scheduler.register("unlock_channel", unlock_handler)        # async def unlock_handler(action: Action)
    Scheduler.schedule(guild.id, "unlock_channel", when, target_id=channel.id, details={"reason": "..."})
    Scheduler.cancel(guild.id, "unlock_channel", target_id=channel.id)

tasks/SchedulerTask.py calls run_due() every minute. Each due action goes through the queue; the row is removed
once its handler has run (or failed: a failing handler is logged by the queue, not retried every minute). An
action cancelled before its handler starts never runs. Actions of a kind with no handler (its feature isn't
loaded) stay in the table until one is registered.

Used by: solved grace period, tag-fix and form timers (02), temporary roles (05), lock timers and scheduled locks
(13), temporary permissions (14), boost grace periods (16), staff-mode expiry (17).
"""
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from classes.kernel.Queue import Queue
from database.transactions.ScheduledActionTransactions import ScheduledActionTransactions


@dataclass(frozen=True)
class Action :
	"""A due action as its handler sees it."""
	id: int
	guild_id: int
	kind: str
	target_id: int | None
	run_at: datetime
	details: dict = field(default_factory=dict)


Handler = Callable[[Action], Awaitable[None]]

_handlers: dict[str, Handler] = {}
# Ids handed to the queue but not finished, so the next minute's check doesn't queue them twice.
_queued: set[int] = set()


def register(kind: str, handler: Handler) -> None :
	"""Registers the handler for a kind. Registering a kind again replaces its handler (safe on cog reload)."""
	_handlers[kind] = handler


def schedule(guild_id: int, kind: str, when: datetime, target_id: int | None = None,
             details: dict | None = None) -> int :
	"""Stores an action to run at `when` (timezone-aware; a naive time is taken as UTC). Returns its id."""
	if when.tzinfo is None :
		when = when.replace(tzinfo=timezone.utc)
	return ScheduledActionTransactions().add(guild_id, kind, when, target_id,
	                                         json.dumps(details) if details else None)


def cancel(guild_id: int, kind: str, target_id: int | None = None) -> int :
	"""Cancels a server's pending actions of a kind (for one target, if given). Returns how many were cancelled."""
	return ScheduledActionTransactions().delete_matching(guild_id, kind, target_id)


def cancel_id(action_id: int) -> bool :
	return ScheduledActionTransactions().delete(action_id)


def pending(guild_id: int, kind: str | None = None, target_id: int | None = None) -> list[Action] :
	return [_to_action(row) for row in ScheduledActionTransactions().pending(guild_id, kind, target_id)]


def run_due(now: datetime | None = None) -> int :
	"""Queues every due action that has a handler. Returns how many were queued."""
	now = now or datetime.now(timezone.utc)
	count = 0
	for row in ScheduledActionTransactions().due(now) :
		if row.id in _queued :
			continue
		if row.kind not in _handlers :
			logging.debug(f"Scheduler: no handler for {row.kind} (action {row.id}); leaving it for later")
			continue
		_queued.add(row.id)
		Queue().add(_run(_to_action(row)), priority=1)
		count += 1
	return count


async def _run(action: Action) -> None :
	try :
		# Cancelled while it waited in the queue: the row is gone, so don't run it.
		if ScheduledActionTransactions().get(action.id) is None :
			return
		try :
			await _handlers[action.kind](action)
		finally :
			ScheduledActionTransactions().delete(action.id)
	finally :
		_queued.discard(action.id)


def _to_action(row) -> Action :
	run_at = row.run_at if row.run_at.tzinfo else row.run_at.replace(tzinfo=timezone.utc)
	return Action(row.id, row.server_id, row.kind, row.target_id, run_at, json.loads(row.details) if row.details else {})
