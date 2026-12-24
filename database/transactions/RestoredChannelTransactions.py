from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update

from database.database import RestoredChannels
from database.transactions.DatabaseTransactions import DatabaseTransactions


class RestoredChannelTransactions(DatabaseTransactions) :
	"""Rows of restored_channels. Use classes/safety/ChannelRestore.py instead of this."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: a channel that isn't claimed could be made twice."""
		session.commit()

	def for_server(self, server_id: int) -> dict[int, int | None] :
		"""What each deleted channel was restored as. None: being made, or the bot stopped while it was."""
		with self.createsession() as session :
			return {row.old_channel_id : row.new_channel_id for row in session.scalars(
				select(RestoredChannels).where(RestoredChannels.server_id == server_id))}

	def unfinished(self, server_id: int) -> list[RestoredChannels] :
		with self.createsession() as session :
			return list(session.scalars(select(RestoredChannels).where(
				RestoredChannels.server_id == server_id, RestoredChannels.new_channel_id.is_(None))))

	def claim(self, server_id: int, old_channel_id: int) -> None :
		"""Saves that this channel is about to be made. One that was restored before and deleted again starts over."""
		with self.createsession() as session :
			session.merge(RestoredChannels(old_channel_id=old_channel_id, server_id=server_id, new_channel_id=None,
			                               started_at=datetime.now(timezone.utc)))
			self.commit(session)

	def finish(self, old_channel_id: int, new_channel_id: int) -> None :
		self._run(update(RestoredChannels).where(RestoredChannels.old_channel_id == old_channel_id)
		          .values(new_channel_id=new_channel_id))

	def release(self, old_channel_id: int) -> None :
		self._run(delete(RestoredChannels).where(RestoredChannels.old_channel_id == old_channel_id))

	def purge_older_than(self, days: int) -> int :
		cutoff = datetime.now(timezone.utc) - timedelta(days=days)
		return self._run(delete(RestoredChannels).where(RestoredChannels.started_at < cutoff))

	def _run(self, statement) -> int :
		with self.createsession() as session :
			result = session.execute(statement)
			self.commit(session)
			return result.rowcount
