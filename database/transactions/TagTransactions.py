from datetime import datetime, timezone

from sqlalchemy import delete, select, update

from database.database import Tags
from database.transactions.DatabaseTransactions import DatabaseTransactions


class TagTransactions(DatabaseTransactions) :
	"""Rows of tags: the texts and embeds members post with /tag."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class, so nothing is reported as saved that isn't."""
		session.commit()

	def by_name(self, server_id: int, name: str) -> Tags | None :
		with self.createsession() as session :
			return session.scalar(select(Tags).where(Tags.server_id == server_id, Tags.name == name))

	def get(self, server_id: int, tag_id: int) -> Tags | None :
		with self.createsession() as session :
			return session.scalar(select(Tags).where(Tags.server_id == server_id, Tags.id == tag_id))

	def for_server(self, server_id: int) -> list[Tags] :
		with self.createsession() as session :
			return list(session.scalars(select(Tags).where(Tags.server_id == server_id).order_by(Tags.name)))

	def names(self, server_id: int) -> list[str] :
		return self._names(Tags.server_id == server_id)

	def names_with_embed(self, server_id: int, embed_id: int) -> list[str] :
		return self._names(Tags.server_id == server_id, Tags.embed_id == embed_id)

	def _names(self, *where) -> list[str] :
		with self.createsession() as session :
			return list(session.scalars(select(Tags.name).where(*where).order_by(Tags.name)))

	def add(self, server_id: int, name: str, text: str | None, embed_id: int | None, created_by: int) -> bool :
		"""False if there already is a tag with this name."""
		if self.by_name(server_id, name) is not None :
			return False
		with self.createsession() as session :
			session.add(Tags(server_id=server_id, name=name, text=text, embed_id=embed_id, created_by=created_by))
			self.commit(session)
		return True

	def update(self, server_id: int, name: str, text: str | None, embed_id: int | None) -> bool :
		with self.createsession() as session :
			result = session.execute(update(Tags).where(Tags.server_id == server_id, Tags.name == name).values(
				text=text, embed_id=embed_id, updated_at=datetime.now(timezone.utc)))
			self.commit(session)
			return result.rowcount > 0

	def remove(self, server_id: int, name: str) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(Tags).where(Tags.server_id == server_id, Tags.name == name))
			self.commit(session)
			return result.rowcount > 0
