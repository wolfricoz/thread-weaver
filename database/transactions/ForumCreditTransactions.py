from sqlalchemy import delete, func, select

from database.database import ForumSolveCredits
from database.transactions.DatabaseTransactions import DatabaseTransactions


class ForumCreditTransactions(DatabaseTransactions) :
	"""Rows of forum_solve_credits: who helped solve which post."""

	def add(self, server_id: int, thread_id: int, helper_ids: list[int], credited_by: int) -> int :
		"""Credits each helper once for the post. Returns how many were added."""
		with self.createsession() as session :
			already = set(session.scalars(select(ForumSolveCredits.helper_id).where(ForumSolveCredits.thread_id == thread_id)))
			new = [helper_id for helper_id in dict.fromkeys(helper_ids) if helper_id not in already]
			session.add_all(ForumSolveCredits(server_id=server_id, thread_id=thread_id, helper_id=helper_id,
			                                  credited_by=credited_by) for helper_id in new)
			self.commit(session)
			return len(new)

	def for_thread(self, thread_id: int) -> list[int] :
		with self.createsession() as session :
			query = select(ForumSolveCredits.helper_id).where(ForumSolveCredits.thread_id == thread_id)
			return list(session.scalars(query.order_by(ForumSolveCredits.id)))

	def count(self, server_id: int, helper_id: int) -> int :
		"""How many posts on this server the member helped to solve."""
		with self.createsession() as session :
			return session.scalar(select(func.count()).select_from(ForumSolveCredits).where(
				ForumSolveCredits.server_id == server_id, ForumSolveCredits.helper_id == helper_id))

	def delete_for_thread(self, thread_id: int) -> int :
		with self.createsession() as session :
			result = session.execute(delete(ForumSolveCredits).where(ForumSolveCredits.thread_id == thread_id))
			self.commit(session)
			return result.rowcount
