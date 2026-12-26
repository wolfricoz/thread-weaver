from sqlalchemy import delete, select, update

from database.database import StaffGroups
from database.transactions.DatabaseTransactions import DatabaseTransactions


class StaffScopeTransactions(DatabaseTransactions) :
	"""Rows of staff_groups. Change them through classes/kernel/StaffScopes.py, which checks and logs."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: a role that keeps its access must not look removed."""
		session.commit()

	def for_server(self, server_id: int) -> list[StaffGroups] :
		with self.createsession() as session :
			return list(session.scalars(select(StaffGroups).where(StaffGroups.server_id == server_id)
			                            .order_by(StaffGroups.id)))

	def set_role(self, server_id: int, role_id: int, group_name: str, commands: str, channels: str | None) -> None :
		"""Gives the role this group; a role has one group, so it leaves the one it had."""
		with self.createsession() as session :
			session.execute(delete(StaffGroups).where(StaffGroups.server_id == server_id, StaffGroups.role_id == role_id))
			session.add(StaffGroups(server_id=server_id, role_id=role_id, group_name=group_name, commands=commands,
			                        channels=channels))
			self.commit(session)

	def remove_role(self, server_id: int, role_id: int) -> None :
		with self.createsession() as session :
			session.execute(delete(StaffGroups).where(StaffGroups.server_id == server_id, StaffGroups.role_id == role_id))
			self.commit(session)

	def update_group(self, server_id: int, group_name: str, **columns) -> None :
		"""Changes every role in the group."""
		with self.createsession() as session :
			session.execute(update(StaffGroups).where(StaffGroups.server_id == server_id,
			                                          StaffGroups.group_name == group_name).values(**columns))
			self.commit(session)
