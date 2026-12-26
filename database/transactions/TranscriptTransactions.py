from datetime import datetime, timedelta

from sqlalchemy import delete, func, literal, or_, select, update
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

	def get(self, server_id: int, number: int) -> Transcript | None :
		"""The transcript of this ticket, unless its time is over and it only waits for the daily purge."""
		with self.createsession() as session :
			return session.scalar(select(Transcript).where(
				Transcript.server_id == server_id, Transcript.ticket_number == number, Transcript.expires_at > func.now()))

	def html(self, transcript_id: int) -> bytes | None :
		"""The compressed file itself."""
		with self.createsession() as session :
			return session.scalar(select(Transcript.html).where(Transcript.id == transcript_id))

	def for_server(self, server_id: int, *which, offset: int = 0, limit: int | None = None) -> tuple[list[Transcript], int] :
		"""A page of the server's transcripts that match `which`, newest first, and how many there are in all."""
		which = (Transcript.server_id == server_id, Transcript.expires_at > func.now(), *which)
		with self.createsession() as session :
			rows = session.scalars(select(Transcript).where(*which).order_by(Transcript.ticket_number.desc())
			                       .offset(offset).limit(limit))
			return list(rows), session.scalar(select(func.count()).select_from(Transcript).where(*which))

	def servers(self) -> list[int] :
		"""The servers that have transcripts."""
		with self.createsession() as session :
			return list(session.scalars(select(Transcript.server_id).distinct()))

	# == How long ==

	def settle(self, server_id: int, days: int, no_sooner_than: datetime) -> list[datetime] :
		"""Applies the server's period to what it already has. Returns the new dates of the transcripts that now go sooner.

		A transcript never gets more time than its member was told. One that loses time never goes before `no_sooner_than`,
		and doing this again later doesn't move that date."""
		wanted = Transcript.created_at + func.least(Transcript.days, days) * literal(timedelta(days=1))
		sooner = func.greatest(wanted, no_sooner_than)
		mine = Transcript.server_id == server_id
		with self.createsession() as session :
			session.execute(update(Transcript).where(mine, Transcript.expires_at < wanted).values(expires_at=wanted))
			changed = list(session.scalars(update(Transcript).where(mine, Transcript.expires_at > sooner).values(
				expires_at=sooner).returning(Transcript.expires_at)))
			self.commit(session)
			return changed

	def purge(self, days: int) -> int :
		"""Deletes what has expired, and whatever is older than any server may keep."""
		return self._run(delete(Transcript).where(or_(
			Transcript.expires_at <= func.now(), Transcript.created_at <= func.now() - timedelta(days=days))))
