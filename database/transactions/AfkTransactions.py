from sqlalchemy import delete, select, update
from sqlalchemy.exc import StatementError

from database.database import AfkStatus
from database.transactions.DatabaseTransactions import DatabaseTransactions


class AfkTransactions(DatabaseTransactions) :
	"""Rows of afk_status. Only classes/utility/Afk.py uses these: it keeps the same rows in memory."""

	def all(self) -> list[AfkStatus] :
		with self.createsession() as session :
			return list(session.scalars(select(AfkStatus)))

	def save(self, row: AfkStatus) -> None :
		"""Adds the row, or replaces the member's old one."""
		with self.createsession() as session :
			session.merge(row)
			try :
				session.flush()  # raises if it can't be saved; commit() only logs that
			except StatementError as e :
				e.hide_parameters = True  # the error is logged, and the member's text isn't
				raise
			self.commit(session)

	def set_missed(self, server_id: int, user_id: int, missed: str) -> None :
		with self.createsession() as session :
			session.execute(update(AfkStatus).where(AfkStatus.server_id == server_id, AfkStatus.user_id == user_id)
			                .values(missed=missed))
			self.commit(session)

	def delete(self, server_id: int, user_id: int | None = None) -> None :
		"""One member's row, or without a member all of the server's."""
		query = delete(AfkStatus).where(AfkStatus.server_id == server_id)
		with self.createsession() as session :
			session.execute(query if user_id is None else query.where(AfkStatus.user_id == user_id))
			self.commit(session)
