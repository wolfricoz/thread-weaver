from sqlalchemy import delete, func, select, update

from database.database import ForumThreads
from database.transactions.DatabaseTransactions import DatabaseTransactions

# Columns a caller may change with update(); the keys (thread, server, forum) never change.
UPDATABLE = {"owner_id", "companion_message_id", "solved_at", "solved_by", "nudge_stage", "nudged_at", "last_activity_at",
             "form_filled", "staff_locked", "first_staff_reply_at", "sla_alerted", "closed_at"}


class ForumThreadTransactions(DatabaseTransactions) :
	"""Rows of forum_threads: the forum posts the bot tracks."""

	def add(self, thread_id: int, server_id: int, forum_id: int, owner_id: int) -> ForumThreads :
		"""Creates the post's row, or returns the existing one (a post is only tracked once)."""
		with self.createsession() as session :
			existing = session.get(ForumThreads, thread_id)
			if existing :
				return existing
			post = ForumThreads(thread_id=thread_id, server_id=server_id, forum_id=forum_id, owner_id=owner_id)
			session.add(post)
			self.commit(session)  # also closes the session
		return self.get(thread_id)

	def get(self, thread_id: int) -> ForumThreads | None :
		with self.createsession() as session :
			return session.get(ForumThreads, thread_id)

	def solved_ids(self, thread_ids: list[int]) -> set[int] :
		"""Which of these posts are marked solved."""
		if not thread_ids :
			return set()
		with self.createsession() as session :
			query = select(ForumThreads.thread_id).where(ForumThreads.thread_id.in_(thread_ids),
			                                             ForumThreads.solved_at.is_not(None))
			return set(session.scalars(query))

	def for_forum(self, forum_id: int) -> dict[int, ForumThreads] :
		"""The forum's tracked posts, by thread id."""
		with self.createsession() as session :
			return {post.thread_id : post for post in
			        session.scalars(select(ForumThreads).where(ForumThreads.forum_id == forum_id))}

	def closed_ids(self, forum_id: int) -> set[int] :
		"""The forum's posts that were closed on purpose."""
		with self.createsession() as session :
			query = select(ForumThreads.thread_id).where(ForumThreads.forum_id == forum_id,
			                                             ForumThreads.closed_at.is_not(None))
			return set(session.scalars(query))

	def clear_closed(self, thread_id: int) -> bool :
		"""The post was opened again, so its quiet time starts over. True if it had been closed on purpose."""
		with self.createsession() as session :
			result = session.execute(update(ForumThreads).where(
				ForumThreads.thread_id == thread_id, ForumThreads.closed_at.is_not(None)).values(
				closed_at=None, last_activity_at=func.now(), nudge_stage=0, nudged_at=None))
			self.commit(session)
			return result.rowcount > 0

	def update(self, thread_id: int, **changes) -> bool :
		unknown = set(changes) - UPDATABLE
		if unknown :
			raise ValueError(f"Not updatable on forum_threads: {', '.join(sorted(unknown))}")
		if not changes :
			return False
		with self.createsession() as session :
			result = session.execute(update(ForumThreads).where(ForumThreads.thread_id == thread_id).values(**changes))
			self.commit(session)
			return result.rowcount > 0

	def delete(self, thread_id: int) -> bool :
		with self.createsession() as session :
			result = session.execute(delete(ForumThreads).where(ForumThreads.thread_id == thread_id))
			self.commit(session)
			return result.rowcount > 0
