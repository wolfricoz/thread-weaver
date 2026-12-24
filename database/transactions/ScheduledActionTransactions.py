from datetime import datetime

from sqlalchemy import delete, select

from database.database import ScheduledActions
from database.transactions.DatabaseTransactions import DatabaseTransactions


class ScheduledActionTransactions(DatabaseTransactions) :
	"""Rows of the scheduled_actions table. Use classes/kernel/Scheduler.py rather than calling this directly."""

	def add(self, server_id: int, kind: str, run_at: datetime, target_id: int | None = None,
	        details: str | None = None) -> int :
		with self.createsession() as session :
			action = ScheduledActions(server_id=server_id, kind=kind, run_at=run_at, target_id=target_id,
			                          details=details)
			session.add(action)
			self.commit(session)
			return action.id

	def get(self, action_id: int) -> ScheduledActions | None :
		with self.createsession() as session :
			return session.get(ScheduledActions, action_id)

	def due(self, now: datetime, limit: int = 500) -> list[ScheduledActions] :
		"""Actions whose time has come, oldest first."""
		with self.createsession() as session :
			query = select(ScheduledActions).where(ScheduledActions.run_at <= now).order_by(
				ScheduledActions.run_at).limit(limit)
			return list(session.scalars(query))

	def pending(self, server_id: int, kind: str | None = None, target_id: int | None = None) -> list[ScheduledActions] :
		with self.createsession() as session :
			query = select(ScheduledActions).where(ScheduledActions.server_id == server_id)
			if kind is not None :
				query = query.where(ScheduledActions.kind == kind)
			if target_id is not None :
				query = query.where(ScheduledActions.target_id == target_id)
			return list(session.scalars(query.order_by(ScheduledActions.run_at)))

	def delete(self, action_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(ScheduledActions).where(ScheduledActions.id == action_id))
			self.commit(session)
			return result.rowcount > 0

	def delete_matching(self, server_id: int, kind: str, target_id: int | None = None) -> int :
		with self.createsession() as session :
			query = delete(ScheduledActions).where(ScheduledActions.server_id == server_id,
			                                       ScheduledActions.kind == kind)
			if target_id is not None :
				query = query.where(ScheduledActions.target_id == target_id)
			result = session.execute(query)
			self.commit(session)
			return result.rowcount
