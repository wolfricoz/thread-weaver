from sqlalchemy import delete, select, update

from database.database import AutomodRules
from database.transactions.DatabaseTransactions import DatabaseTransactions


class AutoModRuleTransactions(DatabaseTransactions) :
	"""Rows of automod_rules. Change them through classes/automod/Rules.py, which checks them."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class, so nothing is reported as saved that isn't."""
		session.commit()

	def for_server(self, server_id: int) -> list[AutomodRules] :
		"""Oldest first."""
		with self.createsession() as session :
			return list(session.scalars(
				select(AutomodRules).where(AutomodRules.server_id == server_id).order_by(AutomodRules.id)))

	def get(self, server_id: int, rule_id: int) -> AutomodRules | None :
		with self.createsession() as session :
			return session.scalar(select(AutomodRules).where(AutomodRules.server_id == server_id,
			                                                 AutomodRules.id == rule_id))

	def add(self, server_id: int, **columns) -> AutomodRules :
		with self.createsession() as session :
			row = AutomodRules(server_id=server_id, **columns)
			session.add(row)
			self.commit(session)
			return row

	def update(self, server_id: int, rule_id: int, **columns) -> AutomodRules | None :
		"""The changed row, or None if it's gone."""
		with self.createsession() as session :
			session.execute(update(AutomodRules).where(AutomodRules.server_id == server_id,
			                                           AutomodRules.id == rule_id).values(**columns))
			self.commit(session)
		return self.get(server_id, rule_id)

	def remove(self, server_id: int, rule_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(AutomodRules).where(AutomodRules.server_id == server_id,
			                                                    AutomodRules.id == rule_id))
			self.commit(session)
			return result.rowcount > 0
