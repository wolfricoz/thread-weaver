from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from database.database import ChannelSnapshots
from database.exceptions.CommitError import CommitError
from database.transactions.DatabaseTransactions import DatabaseTransactions


class SnapshotTransactions(DatabaseTransactions) :
	"""Rows of channel_snapshots. Use classes/safety/Snapshots.py instead of this."""

	def add(self, server_id: int, reason: str, data: bytes) -> int :
		"""Returns the new row's id. Raises CommitError if it wasn't saved: commit() only logs that."""
		with self.createsession() as session :
			row = ChannelSnapshots(server_id=server_id, reason=reason, data=data)
			session.add(row)
			self.commit(session)
			row_id = row.id
		if row_id is None or self.get(server_id, row_id) is None :
			raise CommitError()
		return row_id

	def get(self, server_id: int, snapshot_id: int) -> ChannelSnapshots | None :
		with self.createsession() as session :
			return session.scalar(select(ChannelSnapshots).where(ChannelSnapshots.id == snapshot_id,
			                                                     ChannelSnapshots.server_id == server_id))

	def purge_older_than(self, days: int) -> int :
		cutoff = datetime.now(timezone.utc) - timedelta(days=days)
		with self.createsession() as session :
			result = session.execute(delete(ChannelSnapshots).where(ChannelSnapshots.taken_at < cutoff))
			self.commit(session)
			return result.rowcount
