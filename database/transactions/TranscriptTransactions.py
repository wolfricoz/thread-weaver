from datetime import datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from database.database import TicketTranscriptTerms as Terms, TicketTranscripts as Transcript, Tickets
from database.transactions.DatabaseTransactions import DatabaseTransactions


class TranscriptTransactions(DatabaseTransactions) :
	"""Rows of ticket_transcripts and ticket_transcript_terms. Change them through classes/tickets."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: nobody must be told that something was saved or deleted."""
		session.commit()

	def _run(self, statement) -> int :
		with self.createsession() as session :
			result = session.execute(statement)
			self.commit(session)
			return result.rowcount

	# == What members were told ==

	def agree(self, ticket_id: int, days: int, dm_copy: bool) -> None :
		self._run(insert(Terms).values(ticket_id=ticket_id, days=days, dm_copy=dm_copy))

	def terms(self, ticket_id: int) -> Terms | None :
		with self.createsession() as session :
			return session.get(Terms, ticket_id)

	def mark_made(self, ticket_id: int) -> None :
		self._run(update(Terms).where(Terms.ticket_id == ticket_id).values(made_at=func.now()))

	def not_made(self, after: datetime, before: datetime) -> list[Tickets] :
		"""Tickets that closed in this time, should have a transcript and don't have one."""
		with self.createsession() as session :
			return list(session.scalars(select(Tickets).join(Terms, Terms.ticket_id == Tickets.id).where(
				Tickets.closed_at > after, Tickets.closed_at < before, Tickets.thread_id.is_not(None),
				or_(Terms.made_at.is_(None), Terms.made_at < Tickets.closed_at)).order_by(Tickets.id)))

	# == Transcripts ==

	def save(self, server_id: int, ticket_number: int, **columns) -> None :
		"""Stores a transcript. A ticket that closes again replaces its older one, and what staff decided about it stays."""
		row = insert(Transcript).values(server_id=server_id, ticket_number=ticket_number, **columns)
		self._run(row.on_conflict_do_update(constraint="ticket_transcripts_server_id_number_unique",
		                                    set_={name : row.excluded[name] for name in columns}))
