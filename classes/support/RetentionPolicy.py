"""Retention runner: every feature that stores personal data registers one purge, with its own period.

ServerTasks runs all of them once a day (`run_all`). A purge gets its period in days and returns how many items
it removed. One purge failing is logged and doesn't stop the others. Each period is the one stated in the privacy
policy and the compliance pack's retention schedule; change them together.

    RetentionPolicy.register("tickets", 90, purge_closed_tickets)
"""
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.BoostTransactions import BoostTransactions
from database.transactions.CaseTransactions import CaseTransactions
from database.transactions.CounterTransactions import CounterTransactions
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.GdprTransactions import GdprTransactions
from database.transactions.PermissionChangeTransactions import PermissionChangeTransactions
from database.transactions.RestoredChannelTransactions import RestoredChannelTransactions
from database.transactions.ServerTransactions import ServerTransactions
from database.transactions.SnapshotTransactions import SnapshotTransactions
from database.transactions.StaffModeTransactions import StaffModeTransactions
from database.transactions.TicketTransactions import TicketTransactions

# How long a soft-deleted server is kept before its row is removed for good (privacy policy: 30 days).
RETENTION_DAYS = 30
# How long log files are kept (privacy policy: 7 days). modules/logs.py rotates daily; this purge is the backstop.
LOG_RETENTION_DAYS = 7
LOG_DIR = "logs"
# Channel snapshots, and the permission changes that can be undone with them (runbook 11-5 and 14-1: 7 days).
SNAPSHOT_RETENTION_DAYS = 7
# Boosts, counted from when the boost ended or the member left (runbook 16-1: 90 days).
BOOST_RETENTION_DAYS = 90
# Daily counters (runbook 09-1: 2 years). Numbers only, no personal data.
COUNTER_RETENTION_DAYS = 730
# Ticket records, counted from when the ticket closed (runbook 07-3: 90 days).
TICKET_RETENTION_DAYS = 90
# Who had staff mode, why, who approved it and what they did, counted from the request: 1 year.
STAFF_MODE_RETENTION_DAYS = 365
# Moderation cases, counted from when they were opened: 3 years. A timeout lasts 28 days at most and Discord ends it, so
# no punishment is still running by then.
CASE_RETENTION_DAYS = 1095
# What the bot knows about a forum post, counted from when the post was deleted (DeletedPosts.py): 180 days.
DELETED_POST_RETENTION_DAYS = 180
# The roles that anti-nuke took from someone, counted from when it took them: until staff give them back, at most 90 days.
QUARANTINE_RETENTION_DAYS = 90
# Requests to have data deleted, counted from when they were carried out or cancelled: 2 years.
REMOVAL_REQUEST_RETENTION_DAYS = 730
# Today's file is log.txt; rotated ones are log.txt.MM-DD-YYYY. Files from before 01-12 are log-MM-DD-YYYY.txt.
_DATED_LOG = re.compile(r"^log(?:-(\d{2}-\d{2}-\d{4})\.txt|\.txt\.(\d{2}-\d{2}-\d{4}))$")


@dataclass(frozen=True)
class Purge :
	"""One feature's purge: its name, how many days it keeps data, and the function that purges the rest."""
	name: str
	days: int
	run: Callable[[int], int]


_purges: dict[str, Purge] = {}


def register(name: str, days: int, run: Callable[[int], int]) -> None :
	"""Registers a feature's purge. Registering the same name again replaces it, so reloading a cog is safe."""
	if days < 1 :
		raise ValueError(f"Retention for {name} must be at least 1 day")
	_purges[name] = Purge(name, days, run)


def registered() -> list[Purge] :
	return list(_purges.values())


def run_all() -> dict[str, int | None] :
	"""Runs every registered purge. Returns the number removed per purge, or None for one that failed."""
	results = {}
	for purge in list(_purges.values()) :
		try :
			removed = purge.run(purge.days)
			results[purge.name] = removed
			logging.info(f"Retention: {purge.name}: removed {removed} older than {purge.days} days")
		except Exception as e :
			results[purge.name] = None
			logging.error(f"Retention: {purge.name} failed: {e}", exc_info=True)
	return results


def purge_servers(days: int) -> int :
	"""Removes servers soft-deleted over `days` ago, with everything that cascades from them.

	The only Discord-provided personal data on the servers table is the owner's id and name. While the bot is in
	a server that's operational data; once it has been removed there is no reason to keep it.
	"""
	return ServerTransactions().purge_expired(days)


def purge_log_files(days: int, log_dir: str = LOG_DIR, now: float | None = None) -> int :
	"""Deletes dated log files whose day ended more than `days` days ago. Undated files (today's) are kept."""
	if not os.path.isdir(log_dir) :
		return 0
	cutoff = (now if now is not None else time.time()) - days * 86400
	removed = 0
	for name in os.listdir(log_dir) :
		match = _DATED_LOG.match(name)
		if not match :
			continue
		day = time.mktime(time.strptime(match.group(1) or match.group(2), "%m-%d-%Y"))
		if day + 86400 < cutoff :
			os.remove(os.path.join(log_dir, name))
			removed += 1
	return removed


register("servers", RETENTION_DAYS, purge_servers)
register("log files", LOG_RETENTION_DAYS, purge_log_files)
register("channel snapshots", SNAPSHOT_RETENTION_DAYS, lambda days : SnapshotTransactions().purge_older_than(days))
# Made after the snapshot it came from, so it's never gone before that is.
register("restored channels", SNAPSHOT_RETENTION_DAYS,
         lambda days : RestoredChannelTransactions().purge_older_than(days))
register("permission changes", SNAPSHOT_RETENTION_DAYS,
         lambda days : PermissionChangeTransactions().purge_older_than(days))
register("boosts", BOOST_RETENTION_DAYS, lambda days : BoostTransactions().purge_older_than(days))
register("tickets", TICKET_RETENTION_DAYS, lambda days : TicketTransactions().purge_closed(days))
register("staff mode", STAFF_MODE_RETENTION_DAYS, lambda days : StaffModeTransactions().purge_older_than(
	datetime.now(timezone.utc) - timedelta(days=days)))
register("moderation cases", CASE_RETENTION_DAYS, lambda days : CaseTransactions().purge_older_than(days))
register("deleted forum posts", DELETED_POST_RETENTION_DAYS, lambda days : ForumThreadTransactions().purge_deleted(days))
register("roles taken by anti-nuke", QUARANTINE_RETENTION_DAYS, lambda days : AntiNukeTransactions().purge_older_than(days))
register("removal requests", REMOVAL_REQUEST_RETENTION_DAYS, lambda days : GdprTransactions().purge_finished(days))
register("daily counters", COUNTER_RETENTION_DAYS, lambda days : CounterTransactions().purge_before(
	datetime.now(timezone.utc).date() - timedelta(days=days)))


def enforce_data_retention_policy() -> dict[str, int | None] :
	"""Runs every registered purge. Kept under its old name for the daily task."""
	return run_all()
