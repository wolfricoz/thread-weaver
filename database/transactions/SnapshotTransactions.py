from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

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

	def for_server(self, server_id: int, reasons: list[str], limit: int = 25) -> list[ChannelSnapshots] :
		"""The newest snapshots of these kinds, newest first."""
		with self.createsession() as session :
			return list(session.scalars(select(ChannelSnapshots).where(
				ChannelSnapshots.server_id == server_id, ChannelSnapshots.reason.in_(reasons)).order_by(
				ChannelSnapshots.taken_at.desc(), ChannelSnapshots.id.desc()).limit(limit)))

	def last_taken(self, reason: str) -> dict[int, datetime] :
		"""When each server's last snapshot of this kind was taken."""
		with self.createsession() as session :
			return dict(session.execute(select(ChannelSnapshots.server_id, func.max(ChannelSnapshots.taken_at)).where(
				ChannelSnapshots.reason == reason).group_by(ChannelSnapshots.server_id)).tuples().all())

	def purge_older_than(self, days: int) -> int :
		cutoff = datetime.now(timezone.utc) - timedelta(days=days)
		with self.createsession() as session :
			result = session.execute(delete(ChannelSnapshots).where(ChannelSnapshots.taken_at < cutoff))
			self.commit(session)
			return result.rowcount
