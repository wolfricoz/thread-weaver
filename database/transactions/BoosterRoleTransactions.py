from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from database.database import BoosterRoles
from database.transactions.DatabaseTransactions import DatabaseTransactions


class BoosterRoleTransactions(DatabaseTransactions) :
	"""Rows of booster_roles. See classes/boosts/CustomRoles.py."""

	def get(self, server_id: int, member_id: int) -> BoosterRoles | None :
		with self.createsession() as session :
			return session.get(BoosterRoles, (server_id, member_id))

	def for_server(self, server_id: int) -> list[BoosterRoles] :
		with self.createsession() as session :
			return list(session.scalars(select(BoosterRoles).where(BoosterRoles.server_id == server_id)))

	def of_member(self, member_id: int) -> list[BoosterRoles] :
		"""The member's roles on every server."""
		with self.createsession() as session :
			return list(session.scalars(select(BoosterRoles).where(BoosterRoles.member_id == member_id)
			                            .order_by(BoosterRoles.created_at)))

	def is_booster_role(self, role_id: int) -> bool :
		with self.createsession() as session :
			return session.scalar(select(BoosterRoles.role_id).where(BoosterRoles.role_id == role_id)) is not None

	def save(self, server_id: int, member_id: int, role_id: int) -> None :
		"""Notes that the member's role was made or changed now."""
		with self.createsession() as session, session.begin() :
			session.execute(insert(BoosterRoles).values(server_id=server_id, member_id=member_id, role_id=role_id)
			                .on_conflict_do_update(index_elements=["server_id", "member_id"],
			                                       set_={"role_id" : role_id, "updated_at" : func.now()}))

	def delete_role(self, role_id: int) -> int | None :
		"""Deletes the row of this role. Returns whose it was, or None if it wasn't a booster's."""
		with self.createsession() as session, session.begin() :
			return session.scalar(delete(BoosterRoles).where(BoosterRoles.role_id == role_id)
			                      .returning(BoosterRoles.member_id))
