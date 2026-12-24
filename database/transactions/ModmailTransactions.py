from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from database.database import ModmailBlocks
from database.transactions.DatabaseTransactions import DatabaseTransactions


class ModmailTransactions(DatabaseTransactions) :
	"""Rows of modmail_blocks: who can't write to a server's staff by DM."""

	def block(self, server_id: int, user_id: int, reason: str, blocked_by: int) -> bool :
		"""False if the member was blocked already; the reason they had stays."""
		with self.createsession() as session :
			result = session.execute(insert(ModmailBlocks).values(
				server_id=server_id, user_id=user_id, reason=reason, blocked_by=blocked_by).on_conflict_do_nothing(
				index_elements=[ModmailBlocks.server_id, ModmailBlocks.user_id]))
			self.commit(session)
			return result.rowcount > 0

	def unblock(self, server_id: int, user_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(ModmailBlocks).where(
				ModmailBlocks.server_id == server_id, ModmailBlocks.user_id == user_id))
			self.commit(session)
			return result.rowcount > 0

	def is_blocked(self, server_id: int, user_id: int) -> bool :
		with self.createsession() as session :
			return session.scalar(select(ModmailBlocks.id).where(
				ModmailBlocks.server_id == server_id, ModmailBlocks.user_id == user_id)) is not None

	def blocks(self, server_id: int) -> list[ModmailBlocks] :
		"""The server's blocks, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(ModmailBlocks).where(ModmailBlocks.server_id == server_id).order_by(
				ModmailBlocks.id)))
