from sqlalchemy import delete, or_, select, update

from database.database import StarboardEntries
from database.transactions.DatabaseTransactions import DatabaseTransactions


class StarboardTransactions(DatabaseTransactions) :
	"""Rows of starboard_entries. Writes raise when they fail."""

	def get(self, message_id: int) -> StarboardEntries | None :
		with self.createsession() as session :
			return session.get(StarboardEntries, message_id)

	def servers(self) -> set[int] :
		"""The servers with something on a starboard."""
		with self.createsession() as session :
			return set(session.scalars(select(StarboardEntries.server_id).distinct()))

	def of_messages(self, message_ids: set[int]) -> list[StarboardEntries] :
		return self._find(StarboardEntries.message_id.in_(message_ids))

	def in_channel(self, channel_id: int) -> list[StarboardEntries] :
		"""Everything from this channel, thread or forum, with the threads in it."""
		return self._find(or_(StarboardEntries.channel_id == channel_id, StarboardEntries.parent_id == channel_id))

	def _find(self, condition) -> list[StarboardEntries] :
		with self.createsession() as session :
			return list(session.scalars(select(StarboardEntries).where(condition)))

	def add(self, **values) -> None :
		with self.createsession() as session, session.begin() :
			session.add(StarboardEntries(**values))

	def set_stars(self, message_id: int, stars: int) -> None :
		with self.createsession() as session, session.begin() :
			session.execute(update(StarboardEntries).where(StarboardEntries.message_id == message_id).values(stars=stars))

	def delete(self, message_id: int) -> None :
		with self.createsession() as session, session.begin() :
			session.execute(delete(StarboardEntries).where(StarboardEntries.message_id == message_id))

	def delete_board(self, channel_id: int) -> None :
		"""The starboard channel is gone, and the copies with it."""
		with self.createsession() as session, session.begin() :
			session.execute(delete(StarboardEntries).where(StarboardEntries.starboard_channel_id == channel_id))
