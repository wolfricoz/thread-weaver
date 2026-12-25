"""Undoing a permission change (section 14, runbook item 14-5).

The writer saves every channel it's about to change, with the channels that follow a category. Undo puts the overrides
of those channels back as they were, through the writer again, so it has its own preview, record and log entry.

- "The last change" is the newest one made with /permissions copy, sync, set or template that isn't undone yet and
  still has something to put back. Undoing again goes one change further back. An undo itself can't be undone.
- Locks and panic mode aren't undone here: they save and restore the channels themselves.
- A temporary permission that has ended since stays ended (Temporary.py).
- A change that stopped halfway, because of an error or a restart, can be undone too. One that is still being made can't.
- After 7 days the saved state is deleted, and the change is no longer offered.
"""
import re
from dataclasses import dataclass

import discord

from classes.permissions import Temporary
from classes.permissions.Writer import COPY, PermissionWriter, SET, TEMPLATE, TEMPORARY, UNDO, changes_to_match, is_running
from classes.safety import Snapshots
from classes.support.RetentionPolicy import SNAPSHOT_RETENTION_DAYS
from classes.templating import fit
from database.database import PermissionChanges
from database.transactions.PermissionChangeTransactions import PermissionChangeTransactions

CAN_BE_UNDONE = (COPY, SET, TEMPLATE, TEMPORARY)


class StillRunning(Exception) :
	"""The last change is still being made."""


@dataclass(frozen=True)
class Undo :
	"""The change to undo, and the writer that does it."""
	change: PermissionChanges
	writer: PermissionWriter

	def finished(self, outcome) -> None :
		"""Marks the change undone, unless a channel failed: then undo offers the rest again."""
		if not outcome.failed :
			PermissionChangeTransactions().mark_undone(self.change.id)


def what(row: PermissionChanges) -> str :
	"""What the change was, without how it went: "Copied the permissions of #rules"."""
	return fit(re.split(r": (?:\d+ of \d+ channels? changed|started on \d+ channels?, not finished)\.", row.summary)[0], 300)


def last(guild: discord.Guild, run_by: int) -> Undo | None :
	"""The last change that can be undone, or None. Raises StillRunning."""
	for row in PermissionChangeTransactions().undoable(guild.id, SNAPSHOT_RETENTION_DAYS, CAN_BE_UNDONE) :
		if is_running(row.id) :
			raise StillRunning()
		saved = Snapshots.read(guild.id, row.snapshot_id)
		if saved is None :
			continue
		channels = [channel for channel in map(guild.get_channel, saved.channels) if channel]
		back = [item for channel in channels for item in changes_to_match(channel, Temporary.without_ended(
			guild.id, channel.id, saved.overrides(channel.id), saved.taken_at))]
		writer = PermissionWriter(guild, back, UNDO, run_by, f"Undid \"{what(row)}\"")
		if writer.changes :
			return Undo(row, writer)
	return None
