"""Erasure requests, and the reads and writes behind /gdpr.

Writes here raise when they fail, unlike commit(), which only logs it: a member must not be told that their data is
gone, or will be, when it isn't.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select, update

from database.database import GdprRemovals
from database.exceptions.CommitError import CommitError
from database.transactions.DatabaseTransactions import DatabaseTransactions

# Neither cancelled nor carried out.
_OPEN = (GdprRemovals.cancelled_at.is_(None), GdprRemovals.done_at.is_(None))


class GdprTransactions(DatabaseTransactions) :
	"""Rows of gdpr_removals, and the queries of classes/gdpr/Sources.py."""

	def rows(self, query) -> list :
		with self.createsession() as session :
			return list(session.scalars(query))

	def apply(self, *statements) -> int :
		"""Runs updates and deletes together, all or nothing. Returns how many rows they touched."""
		with self.createsession() as session, session.begin() :
			return sum(session.execute(statement).rowcount for statement in statements)

	def pending(self, user_id: int) -> GdprRemovals | None :
		"""The member's open request, if they have one."""
		with self.createsession() as session :
			return session.scalar(select(GdprRemovals).where(GdprRemovals.user_id == user_id, *_OPEN).order_by(
				GdprRemovals.purge_at).limit(1))

	def add(self, user_id: int, purge_at: datetime) -> GdprRemovals :
		"""Saves a request, or returns the open one: asking twice doesn't move the date."""
		with self.createsession() as session, session.begin() :
			if self.pending(user_id) is None :
				session.add(GdprRemovals(user_id=user_id, purge_at=purge_at))
		saved = self.pending(user_id)
		if saved is None :
			raise CommitError()
		return saved

	def cancel(self, user_id: int) -> bool :
		return self.apply(update(GdprRemovals).where(GdprRemovals.user_id == user_id, *_OPEN).values(
			cancelled_at=func.now())) > 0

	def due(self, now: datetime) -> list[GdprRemovals] :
		return self.rows(select(GdprRemovals).where(GdprRemovals.purge_at <= now, *_OPEN).order_by(GdprRemovals.purge_at))

	def open(self) -> list[GdprRemovals] :
		"""Every request that still runs."""
		return self.rows(select(GdprRemovals).where(*_OPEN).order_by(GdprRemovals.id))

	def is_open(self, removal_id: int) -> bool :
		return bool(self.rows(select(GdprRemovals.id).where(GdprRemovals.id == removal_id, *_OPEN)))

	def mark_done(self, removal_id: int) -> None :
		self.apply(update(GdprRemovals).where(GdprRemovals.id == removal_id).values(done_at=func.now()))

	def purge_finished(self, days: int) -> int :
		"""Deletes requests that were carried out or cancelled over `days` ago. One that still runs is never deleted."""
		before = datetime.now(timezone.utc) - timedelta(days=days)
		return self.apply(delete(GdprRemovals).where(or_(GdprRemovals.done_at < before, GdprRemovals.cancelled_at < before)))
