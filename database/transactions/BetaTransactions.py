from sqlalchemy import delete, select

from database.database import BetaServers, Servers
from database.transactions.DatabaseTransactions import DatabaseTransactions


class BetaTransactions(DatabaseTransactions) :
	"""Rows of beta_servers. Ask AccessControl().outside_beta() instead of this."""

	def ids(self) -> list[int] :
		with self.createsession() as session :
			return list(session.scalars(select(BetaServers.server_id).order_by(BetaServers.added_at, BetaServers.server_id)))

	def add(self, server_id: int) -> bool :
		"""Returns whether the server is in the beta now. Not if it isn't in the servers table yet."""
		with self.createsession() as session :
			if session.get(Servers, server_id) is None :
				return False
			session.merge(BetaServers(server_id=server_id))
			self.commit(session)
		return server_id in self.ids()

	def remove(self, server_id: int) -> bool :
		"""Returns whether the server was in the beta."""
		with self.createsession() as session :
			removed = session.execute(delete(BetaServers).where(BetaServers.server_id == server_id)).rowcount
			self.commit(session)
			return bool(removed)
