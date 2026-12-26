import json

from sqlalchemy import delete, func, select, update

from database.database import Feeds
from database.transactions.DatabaseTransactions import DatabaseTransactions

# How many items per feed are remembered. More than one check looks at (classes/feeds/Poller.py), so an item isn't
# posted again when a website shows an older copy of its feed for a while.
KEEP = 60


class FeedTransactions(DatabaseTransactions) :
	"""Rows of feeds: what is posted where, and which items were seen."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: an item that isn't remembered would be posted again."""
		session.commit()

	def add(self, **values) -> int :
		"""Returns the new feed's id."""
		with self.createsession() as session :
			row = Feeds(**values)
			session.add(row)
			self.commit(session)
			return row.id

	def get(self, feed_id: int) -> Feeds | None :
		with self.createsession() as session :
			return session.get(Feeds, feed_id)

	def for_server(self, server_id: int) -> list[Feeds] :
		"""Oldest first."""
		return self._rows(Feeds.server_id == server_id)

	def running(self) -> list[Feeds] :
		"""Every feed of every server that isn't paused, per server and oldest first."""
		return self._rows(Feeds.paused.is_(None))

	def _rows(self, *where) -> list[Feeds] :
		with self.createsession() as session :
			return list(session.scalars(select(Feeds).where(*where).order_by(Feeds.server_id, Feeds.id)))

	def update(self, feed_id: int, **values) -> bool :
		with self.createsession() as session :
			result = session.execute(update(Feeds).where(Feeds.id == feed_id).values(**values))
			self.commit(session)
			return result.rowcount > 0

	def remove(self, feed_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(Feeds).where(Feeds.id == feed_id))
			self.commit(session)
			return result.rowcount > 0

	def remember(self, feed_id: int, items: list[str], **values) -> None :
		"""Marks these items as seen, and saves `values` with it."""
		with self.createsession() as session :
			row = self._locked(session, feed_id)
			if row is None :
				return
			self._mark(row, items)
			for name, value in values.items() :
				setattr(row, name, value)
			self.commit(session)

	def claim(self, feed_id: int, item: str) -> bool :
		"""Marks one item as seen, right before it's posted. False if it already was, or the feed is gone or paused:
		then it must not be posted."""
		with self.createsession() as session :
			row = self._locked(session, feed_id)
			if row is None or row.paused is not None or item in json.loads(row.recent_items or "[]") :
				return False
			self._mark(row, [item])
			self.commit(session)
			return True

	@staticmethod
	def _locked(session, feed_id: int) -> Feeds | None :
		return session.scalar(select(Feeds).where(Feeds.id == feed_id).with_for_update())

	@staticmethod
	def _mark(row: Feeds, items: list[str]) -> None :
		row.recent_items = json.dumps(list(dict.fromkeys([*items, *json.loads(row.recent_items or "[]")]))[:KEEP])

	def fail(self, feed_id: int, checked_at) -> int :
		"""Counts a failed check. Returns how many there are in a row."""
		with self.createsession() as session :
			failures = session.scalar(update(Feeds).where(Feeds.id == feed_id).values(
				failures=Feeds.failures + 1, checked_at=checked_at).returning(Feeds.failures))
			self.commit(session)
			return failures or 0

	def pause(self, reason: str, *, feed_id: int | None = None, channel_id: int | None = None) -> list[Feeds] :
		"""Pauses one feed, or all of a channel. Returns the ones that were still running, so staff hear it once."""
		chosen = Feeds.id == feed_id if channel_id is None else Feeds.channel_id == channel_id
		with self.createsession() as session :
			rows = list(session.scalars(select(Feeds).where(chosen, Feeds.paused.is_(None)).order_by(Feeds.id)
			                            .with_for_update()))
			for row in rows :
				row.paused = reason
			self.commit(session)
			return rows

	def count(self, server_id: int) -> int :
		with self.createsession() as session :
			return session.scalar(select(func.count()).select_from(Feeds).where(Feeds.server_id == server_id))
