from datetime import datetime, timezone

from sqlalchemy import delete, select, update

from database.database import StickyMessages
from database.transactions.DatabaseTransactions import DatabaseTransactions


class StickyTransactions(DatabaseTransactions) :
	"""Rows of sticky_messages. Writes raise when they fail: which copy is in the channel must be known."""

	def get(self, channel_id: int) -> StickyMessages | None :
		with self.createsession() as session :
			return session.get(StickyMessages, channel_id)

	def places(self) -> dict[int, tuple[int, int]] :
		"""Every sticky message: channel -> its server, and how many older ones that server has."""
		with self.createsession() as session :
			found, count = {}, {}
			for channel_id, server_id in session.execute(select(StickyMessages.channel_id, StickyMessages.server_id).order_by(
					StickyMessages.created_at, StickyMessages.channel_id)) :
				found[channel_id] = server_id, count.get(server_id, 0)
				count[server_id] = count.get(server_id, 0) + 1
			return found

	def for_server(self, server_id: int) -> list[StickyMessages] :
		"""Oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(StickyMessages).where(StickyMessages.server_id == server_id).order_by(
				StickyMessages.created_at, StickyMessages.channel_id)))

	def save(self, channel_id: int, server_id: int, text: str, embed_id: int | None, buttons: str | None) -> None :
		"""A new one, or a new version of the one that is there."""
		with self.createsession() as session, session.begin() :
			row = session.get(StickyMessages, channel_id, with_for_update=True)
			if row is None :
				row = StickyMessages(channel_id=channel_id, server_id=server_id)
				session.add(row)
			row.text, row.embed_id, row.buttons = text, embed_id, buttons

	def posting(self, channel_id: int) -> bool :
		"""Call right before posting, when the old copy is gone. False if the sticky message was removed."""
		return self._change(update(StickyMessages).where(StickyMessages.channel_id == channel_id).values(
			last_message_id=None, posting_since=datetime.now(timezone.utc)))

	def posted(self, channel_id: int, message_id: int | None) -> bool :
		"""The copy that is in the channel now, or None if Discord refused it. False if the sticky message was removed."""
		return self._change(update(StickyMessages).where(StickyMessages.channel_id == channel_id).values(
			last_message_id=message_id, posting_since=None))

	def remove(self, channel_id: int) -> StickyMessages | None :
		"""Returns what was removed."""
		with self.createsession() as session, session.begin() :
			return session.scalar(delete(StickyMessages).where(StickyMessages.channel_id == channel_id).returning(StickyMessages))

	def _change(self, statement) -> bool :
		with self.createsession() as session, session.begin() :
			return session.execute(statement).rowcount > 0
