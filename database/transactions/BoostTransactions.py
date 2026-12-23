from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from database.database import Boosts
from database.transactions.DatabaseTransactions import DatabaseTransactions


class BoostTransactions(DatabaseTransactions) :
	"""Rows of boosts. Writes raise when they fail: classes/boosts/Tracking.py then tries again later."""

	def start(self, server_id: int, member_id: int, started_at: datetime) -> bool :
		"""Saves an open boost. False if the member already has one."""
		with self.createsession() as session, session.begin() :
			return session.scalar(
				insert(Boosts).values(server_id=server_id, member_id=member_id, started_at=started_at)
				.on_conflict_do_nothing(index_elements=["server_id", "member_id"], index_where=Boosts.ended_at.is_(None))
				.returning(Boosts.id)) is not None

	def end(self, server_id: int, member_id: int, has_left: bool = False) -> bool :
		"""Ends the member's open boost now. False if there was none."""
		with self.createsession() as session, session.begin() :
			return session.execute(
				update(Boosts).where(Boosts.server_id == server_id, Boosts.member_id == member_id, Boosts.ended_at.is_(None))
				.values(ended_at=func.now(), left_at=func.now() if has_left else None)).rowcount > 0

	def ended_since(self, server_id: int, member_id: int, since: datetime) -> bool :
		"""Whether an earlier boost of the member ended after this moment."""
		with self.createsession() as session :
			return session.scalar(select(Boosts.id).where(Boosts.server_id == server_id, Boosts.member_id == member_id,
			                                              Boosts.ended_at > since).limit(1)) is not None

	def open_for(self, server_id: int) -> dict[int, datetime] :
		"""Who boosts the server according to us: member ID and since when."""
		with self.createsession() as session :
			return {member_id : started_at for member_id, started_at in session.execute(
				select(Boosts.member_id, Boosts.started_at).where(Boosts.server_id == server_id, Boosts.ended_at.is_(None)))}

	def purge_older_than(self, days: int) -> int :
		"""Deletes boosts that ended over `days` ago. Leaving the server ends a boost too."""
		with self.createsession() as session, session.begin() :
			return session.execute(delete(Boosts).where(
				Boosts.ended_at < datetime.now(timezone.utc) - timedelta(days=days))).rowcount
