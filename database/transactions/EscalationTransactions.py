from sqlalchemy import delete, select

from database.database import EscalationSteps
from database.transactions.DatabaseTransactions import DatabaseTransactions


class EscalationTransactions(DatabaseTransactions) :
	"""Rows of escalation_steps: what happens at how many points."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: a step must not look removed while it still runs."""
		session.commit()

	def for_server(self, server_id: int) -> list[EscalationSteps] :
		"""The server's steps, lowest first."""
		with self.createsession() as session :
			return list(session.scalars(select(EscalationSteps).where(EscalationSteps.server_id == server_id)
			                            .order_by(EscalationSteps.points)))

	def set(self, server_id: int, points: int, action: str, duration: int | None) -> None :
		"""Adds a step, or replaces the one at these points."""
		with self.createsession() as session :
			session.execute(delete(EscalationSteps).where(EscalationSteps.server_id == server_id,
			                                              EscalationSteps.points == points))
			session.add(EscalationSteps(server_id=server_id, points=points, action=action, duration=duration))
			self.commit(session)

	def remove(self, server_id: int, points: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(EscalationSteps).where(EscalationSteps.server_id == server_id,
			                                                       EscalationSteps.points == points))
			self.commit(session)
			return result.rowcount > 0
