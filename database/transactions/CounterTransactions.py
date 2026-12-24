from collections.abc import Mapping
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from database.database import DailyCounters, Servers
from database.transactions.DatabaseTransactions import DatabaseTransactions


class CounterTransactions(DatabaseTransactions) :
	"""Rows of daily_counters. Count through classes/analytics/Counters.py, not here."""

	def add(self, counts: Mapping[tuple[int, date, str, str], int]) -> set[int] :
		"""Adds each count to its row, or makes the row: all of them or, when it raises, none. The keys are (server, day,
		metric, dimension). Returns the servers that have no row in `servers`; their counts are left out."""
		wanted = {key[0] for key in counts}
		with self.createsession() as session, session.begin() :
			known = set(session.scalars(select(Servers.id).where(Servers.id.in_(wanted))))
			rows = [{"server_id" : server, "day" : day, "metric" : metric, "dimension" : dimension, "value" : count}
			        for (server, day, metric, dimension), count in counts.items() if server in known]
			if rows :
				upsert = insert(DailyCounters)
				session.execute(upsert.on_conflict_do_update(
					index_elements=["server_id", "day", "metric", "dimension"],
					set_={"value" : DailyCounters.value + upsert.excluded.value}), rows)
		return wanted - known

	def for_server(self, server_id: int, first: date, last: date) -> list[DailyCounters] :
		"""The server's counts from the first up to and including the last day (UTC), oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(DailyCounters).where(
				DailyCounters.server_id == server_id, DailyCounters.day.between(first, last)).order_by(
				DailyCounters.day, DailyCounters.metric, DailyCounters.dimension)))

	def totals(self, server_id: int, first: date, last: date) -> dict[str, int] :
		"""Each metric's total from the first up to and including the last day (UTC). Metrics without counts are left out."""
		with self.createsession() as session :
			return {metric : int(total) for metric, total in session.execute(
				select(DailyCounters.metric, func.sum(DailyCounters.value)).where(
					DailyCounters.server_id == server_id, DailyCounters.day.between(first, last))
				.group_by(DailyCounters.metric))}

	def first_day(self, server_id: int) -> date | None :
		"""The first day something was counted on this server, as far back as the counts are kept."""
		with self.createsession() as session :
			return session.scalar(select(func.min(DailyCounters.day)).where(DailyCounters.server_id == server_id))

	def purge_before(self, day: date) -> int :
		"""Deletes the counts of every day before this one. Returns how many rows."""
		with self.createsession() as session, session.begin() :
			return session.execute(delete(DailyCounters).where(DailyCounters.day < day)).rowcount
