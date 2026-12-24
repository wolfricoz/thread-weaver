import json
from collections.abc import Collection
from datetime import date, time

from sqlalchemy import delete, select, update

from database.database import LockdownSnapshots, LockSchedules
from database.transactions.DatabaseTransactions import DatabaseTransactions


class LockScheduleTransactions(DatabaseTransactions) :
	"""Rows of lock_schedules. Writes raise when they fail. Use classes/utility/LockSchedules.py instead of this."""

	def for_server(self, server_id: int) -> list[LockSchedules] :
		"""Oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(LockSchedules).where(LockSchedules.server_id == server_id).order_by(
				LockSchedules.id)))

	def servers(self, reason: str) -> set[int] :
		"""The servers with a schedule, or with a channel that is still locked for this reason."""
		with self.createsession() as session :
			return {*session.scalars(select(LockSchedules.server_id).distinct()), *session.scalars(
				select(LockdownSnapshots.server_id).where(LockdownSnapshots.reason == reason).distinct())}

	def add(self, server_id: int, channel_id: int, lock_time: time, unlock_time: time, days: Collection[int],
	        lock_message: str, unlock_message: str) -> int :
		with self.createsession() as session, session.begin() :
			row = LockSchedules(server_id=server_id, channel_id=channel_id, lock_time=lock_time, unlock_time=unlock_time,
			                    days=",".join(map(str, sorted(days))), lock_message=lock_message,
			                    unlock_message=unlock_message)
			session.add(row)
			session.flush()
			return row.id

	def remove(self, server_id: int, ids: Collection[int]) -> None :
		with self.createsession() as session, session.begin() :
			session.execute(delete(LockSchedules).where(LockSchedules.server_id == server_id, LockSchedules.id.in_(list(ids))))

	def set_window(self, schedule_id: int, day: date | None) -> None :
		"""The day its hours began, or None when they are over. Nobody opened a channel in these hours yet."""
		self._change(schedule_id, window_day=day, opened="[]")

	def set_opened(self, schedule_id: int, channel_ids: Collection[int]) -> None :
		self._change(schedule_id, opened=json.dumps(sorted(channel_ids)))

	def _change(self, schedule_id: int, **columns) -> None :
		with self.createsession() as session, session.begin() :
			session.execute(update(LockSchedules).where(LockSchedules.id == schedule_id).values(**columns))
