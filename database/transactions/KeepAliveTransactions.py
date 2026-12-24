from sqlalchemy import delete, select

from database.database import KeepAlive
from database.transactions.DatabaseTransactions import DatabaseTransactions


class KeepAliveTransactions(DatabaseTransactions) :
	"""Rows of keep_alive: the threads, and channels full of threads, that stay open."""

	def add(self, target_id: int, server_id: int, is_channel: bool, added_by: int) -> bool :
		"""False if it was already kept alive."""
		with self.createsession() as session :
			if session.get(KeepAlive, target_id) :
				return False
			session.add(KeepAlive(target_id=target_id, server_id=server_id, is_channel=is_channel, added_by=added_by))
			self.commit(session)
		return True

	def remove(self, target_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(KeepAlive).where(KeepAlive.target_id == target_id))
			self.commit(session)
			return result.rowcount > 0

	def for_server(self, server_id: int) -> list[KeepAlive] :
		"""The server's entries, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(KeepAlive).where(KeepAlive.server_id == server_id).order_by(
				KeepAlive.created_at, KeepAlive.target_id)))
