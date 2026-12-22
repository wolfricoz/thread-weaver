from sqlalchemy import delete, select, update

from database.database import PermissionTemplates
from database.transactions.DatabaseTransactions import DatabaseTransactions


class PermissionTemplateTransactions(DatabaseTransactions) :
	"""Rows of permission_templates. Use classes/permissions/Templates.py instead of this."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: a template that wasn't saved must not look saved."""
		session.commit()

	def for_server(self, server_id: int) -> list[PermissionTemplates] :
		with self.createsession() as session :
			return list(session.scalars(select(PermissionTemplates).where(PermissionTemplates.server_id == server_id)
			                            .order_by(PermissionTemplates.name)))

	def add(self, server_id: int, name: str, overwrites: str, created_by: int) -> None :
		with self.createsession() as session :
			session.add(PermissionTemplates(server_id=server_id, name=name, overwrites=overwrites, created_by=created_by))
			self.commit(session)

	def update(self, server_id: int, template_id: int, overwrites: str) -> bool :
		"""False if the template is gone."""
		with self.createsession() as session :
			result = session.execute(update(PermissionTemplates).where(
				PermissionTemplates.server_id == server_id, PermissionTemplates.id == template_id)
			                         .values(overwrites=overwrites))
			self.commit(session)
			return result.rowcount > 0

	def remove(self, server_id: int, template_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(PermissionTemplates).where(
				PermissionTemplates.server_id == server_id, PermissionTemplates.id == template_id))
			self.commit(session)
			return result.rowcount > 0
