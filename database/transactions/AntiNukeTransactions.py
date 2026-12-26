from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update

from database.database import AntiNukeQuarantine, AntiNukeTrusted
from database.transactions.DatabaseTransactions import DatabaseTransactions


class AntiNukeTransactions(DatabaseTransactions) :
	"""Rows of antinuke_trusted and antinuke_quarantine. Use classes/safety/AntiNuke.py instead of this."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: no role may be taken that isn't saved."""
		session.commit()

	# == The trusted list ==

	def trusted(self, server_id: int) -> list[AntiNukeTrusted] :
		with self.createsession() as session :
			return list(session.scalars(select(AntiNukeTrusted).where(AntiNukeTrusted.server_id == server_id)
			                            .order_by(AntiNukeTrusted.id)))

	def is_trusted(self, server_id: int, user_id: int) -> bool :
		with self.createsession() as session :
			return session.scalar(select(AntiNukeTrusted.id).where(
				AntiNukeTrusted.server_id == server_id, AntiNukeTrusted.user_id == user_id)) is not None

	def trust(self, server_id: int, user_id: int, added_by: int) -> None :
		with self.createsession() as session :
			session.add(AntiNukeTrusted(server_id=server_id, user_id=user_id, added_by=added_by))
			self.commit(session)

	def untrust(self, server_id: int, user_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(AntiNukeTrusted).where(
				AntiNukeTrusted.server_id == server_id, AntiNukeTrusted.user_id == user_id))
			self.commit(session)
			return result.rowcount > 0

	# == Roles that were taken ==

	def quarantined(self, server_id: int, member_id: int) -> AntiNukeQuarantine | None :
		with self.createsession() as session :
			return session.scalar(select(AntiNukeQuarantine).where(
				AntiNukeQuarantine.server_id == server_id, AntiNukeQuarantine.member_id == member_id))

	def get(self, row_id: int) -> AntiNukeQuarantine | None :
		with self.createsession() as session :
			return session.get(AntiNukeQuarantine, row_id)

	def quarantine(self, server_id: int, member_id: int, role_ids: list[int], reason: str) -> int :
		"""Saves the roles that are about to be taken, next to the ones that were taken before. Returns the row's id."""
		with self.createsession() as session :
			row = session.scalar(select(AntiNukeQuarantine).where(
				AntiNukeQuarantine.server_id == server_id, AntiNukeQuarantine.member_id == member_id).with_for_update())
			before = row.roles.split(",") if row else []
			roles = ",".join(dict.fromkeys([*before, *map(str, role_ids)]))
			if row is None :
				row = AntiNukeQuarantine(server_id=server_id, member_id=member_id, roles=roles, reason=reason)
				session.add(row)
			else :
				row.roles, row.reason, row.created_at = roles, reason, func.now()
			self.commit(session)
			return row.id

	def keep_only(self, row_id: int, role_ids: list[int]) -> None :
		with self.createsession() as session :
			session.execute(update(AntiNukeQuarantine).where(AntiNukeQuarantine.id == row_id)
			                .values(roles=",".join(map(str, role_ids))))
			self.commit(session)

	def purge_older_than(self, days: int) -> int :
		"""Forgets roles that were taken over `days` ago and not given back. Taking more roles starts that over."""
		with self.createsession() as session :
			result = session.execute(delete(AntiNukeQuarantine).where(
				AntiNukeQuarantine.created_at < datetime.now(timezone.utc) - timedelta(days=days)))
			self.commit(session)
			return result.rowcount

	def release(self, row_id: int) -> None :
		with self.createsession() as session :
			session.execute(delete(AntiNukeQuarantine).where(AntiNukeQuarantine.id == row_id))
			self.commit(session)
