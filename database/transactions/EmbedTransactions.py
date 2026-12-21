import json
from datetime import datetime, timezone

from sqlalchemy import delete, select, update

from database.database import SavedEmbeds
from database.transactions.DatabaseTransactions import DatabaseTransactions


class EmbedTransactions(DatabaseTransactions) :
	"""Rows of saved_embeds. Change them through classes/automation/Embeds.py, which checks the embed."""

	def get(self, server_id: int, embed_id: int) -> SavedEmbeds | None :
		return self._one(SavedEmbeds.server_id == server_id, SavedEmbeds.id == embed_id)

	def by_name(self, server_id: int, name: str) -> SavedEmbeds | None :
		return self._one(SavedEmbeds.server_id == server_id, SavedEmbeds.name == name)

	def _one(self, *where) -> SavedEmbeds | None :
		with self.createsession() as session :
			return session.scalar(select(SavedEmbeds).where(*where))

	def for_server(self, server_id: int) -> list[SavedEmbeds] :
		with self.createsession() as session :
			return list(session.scalars(
				select(SavedEmbeds).where(SavedEmbeds.server_id == server_id).order_by(SavedEmbeds.name)))

	def names(self, server_id: int) -> list[str] :
		with self.createsession() as session :
			return list(session.scalars(
				select(SavedEmbeds.name).where(SavedEmbeds.server_id == server_id).order_by(SavedEmbeds.name)))

	def add(self, server_id: int, name: str, data: dict, created_by: int | None) -> SavedEmbeds | None :
		with self.createsession() as session :
			session.add(SavedEmbeds(server_id=server_id, name=name, embed=json.dumps(data), created_by=created_by))
			self.commit(session)
		return self.by_name(server_id, name)

	def update(self, server_id: int, embed_id: int, data: dict) -> bool :
		with self.createsession() as session :
			result = session.execute(update(SavedEmbeds).where(
				SavedEmbeds.server_id == server_id, SavedEmbeds.id == embed_id).values(
				embed=json.dumps(data), updated_at=datetime.now(timezone.utc)))
			self.commit(session)
			return result.rowcount > 0

	def remove(self, server_id: int, embed_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(SavedEmbeds).where(SavedEmbeds.server_id == server_id,
			                                                   SavedEmbeds.id == embed_id))
			self.commit(session)
			return result.rowcount > 0

	def forget_member(self, user_id: int) -> int :
		"""Clears who made it, for a member's data removal (04-7). The embeds stay: they belong to the server."""
		with self.createsession() as session :
			result = session.execute(update(SavedEmbeds).where(SavedEmbeds.created_by == user_id).values(created_by=None))
			self.commit(session)
			return result.rowcount
