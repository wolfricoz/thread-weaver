from sqlalchemy import delete, select, update

from database.database import Autoresponders
from database.transactions.DatabaseTransactions import DatabaseTransactions


class AutoresponderTransactions(DatabaseTransactions) :
	"""Rows of autoresponders. Change them through classes/automation/Autoresponders.py, which checks them."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class, so nothing is reported as saved that isn't."""
		session.commit()

	def for_server(self, server_id: int) -> list[Autoresponders] :
		"""Oldest first; that's the order they are tried in."""
		with self.createsession() as session :
			return list(session.scalars(
				select(Autoresponders).where(Autoresponders.server_id == server_id).order_by(Autoresponders.id)))

	def by_name(self, server_id: int, name: str) -> Autoresponders | None :
		with self.createsession() as session :
			return session.scalar(select(Autoresponders).where(Autoresponders.server_id == server_id,
			                                                   Autoresponders.name == name))

	def add(self, server_id: int, name: str, **columns) -> Autoresponders :
		with self.createsession() as session :
			session.add(Autoresponders(server_id=server_id, name=name, **columns))
			self.commit(session)
		return self.by_name(server_id, name)

	def update(self, server_id: int, name: str, **columns) -> Autoresponders | None :
		"""The changed row, or None if it's gone."""
		with self.createsession() as session :
			session.execute(update(Autoresponders).where(Autoresponders.server_id == server_id,
			                                             Autoresponders.name == name).values(**columns))
			self.commit(session)
		return self.by_name(server_id, name)

	def remove(self, server_id: int, name: str) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(Autoresponders).where(Autoresponders.server_id == server_id,
			                                                      Autoresponders.name == name))
			self.commit(session)
			return result.rowcount > 0

	def names_with_embed(self, server_id: int, embed_id: int) -> list[str] :
		return [row.name for row in self.for_server(server_id) if row.embed_id == embed_id]
