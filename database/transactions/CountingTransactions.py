from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import delete, select, update

from database.database import CountingChannels
from database.transactions.DatabaseTransactions import DatabaseTransactions

RESET, DELETE_ONLY = "reset", "delete"


class Outcome(StrEnum) :
	"""What a number did to the count."""
	RIGHT = "right"
	TWICE = "twice"  # the same person as the last number: nothing changed
	REFUSED = "refused"  # wrong, and the channel only deletes wrong numbers: nothing changed
	RUINED = "ruined"  # wrong: the count is back to 0


@dataclass(frozen=True)
class Count :
	"""The outcome of one number, with the count as it was before it."""
	outcome: Outcome
	before: int
	high_score: int
	ruined_role_id: int | None


class CountingTransactions(DatabaseTransactions) :
	"""Rows of counting_channels. Writes raise when they fail: a number that is confirmed is saved."""

	def add(self, channel_id: int, server_id: int, mode: str, ruined_role_id: int | None) -> bool :
		"""False if the channel already counts."""
		with self.createsession() as session, session.begin() :
			if session.get(CountingChannels, channel_id) :
				return False
			session.add(CountingChannels(channel_id=channel_id, server_id=server_id, mode=mode,
			                             ruined_role_id=ruined_role_id))
		return True

	def get(self, channel_id: int) -> CountingChannels | None :
		with self.createsession() as session :
			return session.get(CountingChannels, channel_id)

	def ids(self) -> list[int] :
		"""Every counting channel of every server."""
		with self.createsession() as session :
			return list(session.scalars(select(CountingChannels.channel_id)))

	def for_server(self, server_id: int) -> list[CountingChannels] :
		with self.createsession() as session :
			return list(session.scalars(select(CountingChannels).where(CountingChannels.server_id == server_id).order_by(
				CountingChannels.channel_id)))

	def count(self, channel_id: int, number: int, member_id: int, message_id: int) -> Count | None :
		"""Judges one number and saves the result. None if the channel doesn't count (any more).

		The row is locked from reading to writing. That is the lock per channel: of two numbers at the same moment, the
		second one is judged against what the first one left."""
		with self.createsession() as session, session.begin() :
			row = session.get(CountingChannels, channel_id, with_for_update=True)
			if row is None :
				return None
			before, outcome = row.current, Outcome.RUINED
			if row.last_counter_id == member_id :
				outcome = Outcome.TWICE
			elif number == before + 1 :
				outcome = Outcome.RIGHT
				row.current, row.last_counter_id, row.last_message_id = number, member_id, message_id
				if number > row.high_score :
					row.high_score, row.high_score_at = number, datetime.now(timezone.utc)
			elif row.mode == DELETE_ONLY :
				outcome = Outcome.REFUSED
			else :
				row.current, row.last_counter_id, row.last_message_id = 0, None, None
			return Count(outcome, before, row.high_score, row.ruined_role_id)

	def move_last_message(self, channel_id: int, old_id: int, new_id: int) -> bool :
		"""The number of the last count now stands in another message. False if the count went on in the meantime."""
		return self._change(update(CountingChannels).where(
			CountingChannels.channel_id == channel_id, CountingChannels.last_message_id == old_id).values(
			last_message_id=new_id))

	def set(self, channel_id: int, **values) -> bool :
		return self._change(update(CountingChannels).where(CountingChannels.channel_id == channel_id).values(**values))

	def remove(self, channel_id: int) -> bool :
		return self._change(delete(CountingChannels).where(CountingChannels.channel_id == channel_id))

	def _change(self, statement) -> bool :
		with self.createsession() as session, session.begin() :
			return session.execute(statement).rowcount > 0
