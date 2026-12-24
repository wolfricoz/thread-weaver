from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update

from database.database import PermissionChanges
from database.exceptions.CommitError import CommitError
from database.transactions.DatabaseTransactions import DatabaseTransactions


class PermissionChangeTransactions(DatabaseTransactions) :
	"""Rows of permission_changes: every permission change the bot made, for the log and undo."""

	def add(self, server_id: int, run_by: int | None, kind: str, summary: str, snapshot_id: int) -> int :
		"""Returns the new row's id. Raises CommitError if it wasn't saved: commit() only logs that."""
		with self.createsession() as session :
			row = PermissionChanges(server_id=server_id, run_by=run_by, kind=kind, summary=summary,
			                        snapshot_id=snapshot_id)
			session.add(row)
			self.commit(session)
			row_id = row.id
		if row_id is None or self.get(server_id, row_id) is None :
			raise CommitError()
		return row_id

	def get(self, server_id: int, change_id: int) -> PermissionChanges | None :
		with self.createsession() as session :
			return session.scalar(select(PermissionChanges).where(PermissionChanges.id == change_id,
			                                                      PermissionChanges.server_id == server_id))

	def set_summary(self, change_id: int, summary: str) -> None :
		with self.createsession() as session :
			session.execute(update(PermissionChanges).where(PermissionChanges.id == change_id).values(summary=summary))
			self.commit(session)

	def purge_older_than(self, days: int) -> int :
		cutoff = datetime.now(timezone.utc) - timedelta(days=days)
		with self.createsession() as session :
			result = session.execute(delete(PermissionChanges).where(PermissionChanges.created_at < cutoff))
			self.commit(session)
			return result.rowcount
