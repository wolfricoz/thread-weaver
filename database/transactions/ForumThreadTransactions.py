from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select, update

from database.database import ForumThreads
from database.transactions.DatabaseTransactions import DatabaseTransactions

# Columns a caller may change with update(); the keys (thread, server, forum) never change.
UPDATABLE = {"owner_id", "companion_message_id", "solved_at", "solved_by", "nudge_stage", "nudged_at", "last_activity_at",
             "form_filled", "staff_locked", "first_staff_reply_at", "sla_alerted", "closed_at"}


class ForumThreadTransactions(DatabaseTransactions) :
	"""Rows of forum_threads: the forum posts the bot tracks."""

	# A deleted post's row stays for 180 days. Until then only purge_deleted() sees it: everything else reads as if it's gone.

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
			post = session.get(ForumThreads, thread_id)
			return post if post is None or post.deleted_at is None else None

	def solved_ids(self, thread_ids: list[int]) -> set[int] :
		"""Which of these posts are marked solved."""
		if not thread_ids :
			return set()
		with self.createsession() as session :
			query = select(ForumThreads.thread_id).where(ForumThreads.thread_id.in_(thread_ids),
			                                             ForumThreads.solved_at.is_not(None), ForumThreads.deleted_at.is_(None))
			return set(session.scalars(query))

	def for_forum(self, forum_id: int) -> dict[int, ForumThreads] :
		"""The forum's tracked posts, by thread id."""
		with self.createsession() as session :
			return {post.thread_id : post for post in
			        session.scalars(select(ForumThreads).where(ForumThreads.forum_id == forum_id,
			                                                   ForumThreads.deleted_at.is_(None)))}

	def closed_ids(self, forum_id: int) -> set[int] :
		"""The forum's posts that were closed on purpose."""
		with self.createsession() as session :
			query = select(ForumThreads.thread_id).where(ForumThreads.forum_id == forum_id,
			                                             ForumThreads.closed_at.is_not(None), ForumThreads.deleted_at.is_(None))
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

	# == Deleted posts ==

	def mark_deleted(self, *, thread_id: int | None = None, forum_id: int | None = None) -> int :
		"""Notes that a post, or every post of a forum, no longer exists. The first time counts. Returns how many are new."""
		if (thread_id is None) == (forum_id is None) :
			raise ValueError("Name a post or a forum")
		which = ForumThreads.thread_id == thread_id if forum_id is None else ForumThreads.forum_id == forum_id
		return self._change(update(ForumThreads).where(which, ForumThreads.deleted_at.is_(None)).values(
			deleted_at=datetime.now(timezone.utc)))

	def mark_checked(self, thread_ids: Iterable[int]) -> None :
		"""Discord was asked about these posts just now."""
		self._change(update(ForumThreads).where(ForumThreads.thread_id.in_(list(thread_ids))).values(
			checked_at=datetime.now(timezone.utc)))

	def to_check(self, server_ids: Iterable[int], days: int, limit: int) -> list[ForumThreads] :
		"""Posts nobody looked at for `days` days, the longest ago first; new ones count from when they were made."""
		before = datetime.now(timezone.utc) - timedelta(days=days)
		with self.createsession() as session :
			return list(session.scalars(select(ForumThreads).where(
				ForumThreads.server_id.in_(list(server_ids)), ForumThreads.deleted_at.is_(None), ForumThreads.created_at < before,
				or_(ForumThreads.checked_at.is_(None), ForumThreads.checked_at < before)).order_by(
				ForumThreads.checked_at.asc().nulls_first(), ForumThreads.thread_id).limit(limit)))

	def is_to_check(self, thread_id: int, days: int) -> bool :
		"""Whether it still has to be looked at: another check may have done that."""
		post, before = self.get(thread_id), datetime.now(timezone.utc) - timedelta(days=days)
		return post is not None and (post.checked_at is None or post.checked_at < before)

	def purge_deleted(self, days: int) -> int :
		"""Deletes the rows of posts that were deleted over `days` ago."""
		return self._change(delete(ForumThreads).where(
			ForumThreads.deleted_at < datetime.now(timezone.utc) - timedelta(days=days)))

	def _change(self, statement) -> int :
		"""Raises when it fails, unlike commit(). Returns how many rows it was about."""
		with self.createsession() as session, session.begin() :
			return session.execute(statement).rowcount
