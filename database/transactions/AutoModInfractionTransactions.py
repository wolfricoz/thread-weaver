from datetime import datetime

from sqlalchemy import delete, func, select

from database.database import AutomodInfractions
from database.transactions.DatabaseTransactions import DatabaseTransactions


class AutoModInfractionTransactions(DatabaseTransactions) :
	"""Rows of automod_infractions. Use classes/automod/Infractions.py."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class."""
		session.commit()

	def add(self, rows: list[AutomodInfractions]) -> None :
		with self.createsession() as session :
			session.add_all(rows)
			self.commit(session)

	def for_member(self, member_id: int, server_id: int | None = None, limit: int | None = None) \
			-> list[AutomodInfractions] :
		"""A member's infractions, newest first: on one server, or without one on every server."""
		query = select(AutomodInfractions).where(AutomodInfractions.member_id == member_id)
		if server_id is not None :
			query = query.where(AutomodInfractions.server_id == server_id)
		with self.createsession() as session :
			return list(session.scalars(query.order_by(AutomodInfractions.id.desc()).limit(limit)))

	def count(self, server_id: int, member_id: int, since: datetime | None = None) -> int :
		query = select(func.count()).select_from(AutomodInfractions).where(
			AutomodInfractions.server_id == server_id, AutomodInfractions.member_id == member_id)
		if since is not None :
			query = query.where(AutomodInfractions.created_at > since)
		with self.createsession() as session :
			return session.scalar(query)

	def servers(self) -> list[int] :
		with self.createsession() as session :
			return list(session.scalars(select(AutomodInfractions.server_id).distinct()))

	def purge(self, server_id: int, before: datetime) -> int :
		"""Deletes a server's old infractions, except the ones that led to a case: those go with the case."""
		with self.createsession() as session :
			result = session.execute(delete(AutomodInfractions).where(
				AutomodInfractions.server_id == server_id, AutomodInfractions.case_id.is_(None),
				AutomodInfractions.created_at < before))
			self.commit(session)
			return result.rowcount
