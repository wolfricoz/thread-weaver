"""Members whose standing is switched off, because they objected to it (/dev standing).

Writes here raise when they fail, unlike commit(), which only logs it: we tell the member that it's off.
"""
from sqlalchemy import delete, select

from database.database import StandingObjections
from database.transactions.DatabaseTransactions import DatabaseTransactions


class StandingTransactions(DatabaseTransactions) :
	"""Rows of standing_objections. They count on every server."""

	def is_off(self, user_id: int) -> bool :
		with self.createsession() as session :
			return session.get(StandingObjections, user_id) is not None

	def switch_off(self, user_id: int) -> bool :
		"""Returns whether that changed anything. Doing it twice keeps the first date."""
		with self.createsession() as session, session.begin() :
			if session.get(StandingObjections, user_id) is not None :
				return False
			session.add(StandingObjections(user_id=user_id))
			return True

	def switch_on(self, user_id: int) -> bool :
		"""Returns whether it was off."""
		with self.createsession() as session, session.begin() :
			return bool(session.execute(delete(StandingObjections).where(StandingObjections.user_id == user_id)).rowcount)

	def all(self) -> list[StandingObjections] :
		"""Newest first."""
		with self.createsession() as session :
			return list(session.scalars(select(StandingObjections).order_by(
				StandingObjections.since.desc(), StandingObjections.user_id)))
