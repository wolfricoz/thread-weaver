from datetime import datetime, timezone

from sqlalchemy import delete, func, select, update

from data.enums.Suggestions import SuggestionStatus
from database.database import Suggestions, SuggestionVotes
from database.transactions.DatabaseTransactions import DatabaseTransactions


class VotingClosed(Exception) :
	"""The suggestion was decided on, or the bot doesn't follow it any more."""


class SuggestionTransactions(DatabaseTransactions) :
	"""Rows of suggestions and suggestion_votes. Writes raise when they fail."""

	def add(self, thread_id: int, server_id: int, forum_id: int, author_id: int) -> Suggestions :
		"""Creates the suggestion, or returns the existing one."""
		with self.createsession() as session, session.begin() :
			row = session.get(Suggestions, thread_id)
			if row is None :
				row = Suggestions(thread_id=thread_id, server_id=server_id, forum_id=forum_id, author_id=author_id)
				session.add(row)
		return row

	def get(self, thread_id: int) -> Suggestions | None :
		with self.createsession() as session :
			return session.get(Suggestions, thread_id)

	def set_message(self, thread_id: int, message_id: int) -> None :
		with self.createsession() as session, session.begin() :
			session.execute(update(Suggestions).where(Suggestions.thread_id == thread_id).values(vote_message_id=message_id))

	def decide(self, thread_id: int, status: SuggestionStatus, by: int, reason: str) -> bool :
		"""False if that already is its status."""
		with self.createsession() as session, session.begin() :
			return session.execute(update(Suggestions).where(
				Suggestions.thread_id == thread_id, Suggestions.status != status).values(
				status=status, decided_by=by, reason=reason, decided_at=datetime.now(timezone.utc))).rowcount > 0

	def vote(self, thread_id: int, user_id: int, up: bool) -> bool | None :
		"""Saves a vote, instead of the member's earlier one. The same vote again takes it back. Returns the vote they
		have now, None for none. Raises VotingClosed."""
		with self.createsession() as session, session.begin() :
			# Locked, so a decision or a second click by the same member waits for this one.
			row = session.get(Suggestions, thread_id, with_for_update=True)
			if row is None or row.status != SuggestionStatus.PENDING :
				raise VotingClosed()
			vote = session.get(SuggestionVotes, (thread_id, user_id))
			if vote is None :
				session.add(SuggestionVotes(thread_id=thread_id, user_id=user_id, up=up))
			elif vote.up == up :
				session.delete(vote)
				return None
			else :
				vote.up = up
			return up

	def votes(self, thread_id: int) -> tuple[int, int] :
		"""How many are for and against."""
		with self.createsession() as session :
			found = dict(session.execute(select(SuggestionVotes.up, func.count()).where(
				SuggestionVotes.thread_id == thread_id).group_by(SuggestionVotes.up)).all())
		return found.get(True, 0), found.get(False, 0)

	def delete(self, thread_id: int) -> bool :
		"""The votes go with it."""
		with self.createsession() as session, session.begin() :
			return session.execute(delete(Suggestions).where(Suggestions.thread_id == thread_id)).rowcount > 0

	def delete_forum(self, forum_id: int) -> int :
		with self.createsession() as session, session.begin() :
			return session.execute(delete(Suggestions).where(Suggestions.forum_id == forum_id)).rowcount
