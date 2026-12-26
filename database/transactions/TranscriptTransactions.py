from datetime import datetime, timedelta

from sqlalchemy import delete, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from database.database import TicketTranscriptTerms as Terms, TicketTranscripts as Transcript, Tickets, TranscriptDeletions, \
	TranscriptPosts, TranscriptServers
from database.transactions.DatabaseTransactions import DatabaseTransactions


class TranscriptTransactions(DatabaseTransactions) :
	"""Rows of ticket_transcripts and the tables that go with it. Change them through classes/tickets."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: nobody must be told that something was saved or deleted."""
		session.commit()

	def _run(self, statement) -> int :
		with self.createsession() as session :
			result = session.execute(statement)
			self.commit(session)
			return result.rowcount

	# == What the server agreed to ==

	def server(self, server_id: int) -> TranscriptServers | None :
		with self.createsession() as session :
			return session.get(TranscriptServers, server_id)

	def accept(self, server_id: int, version: int, user_id: int) -> None :
		"""Someone accepts the terms for the server. Only the last time is kept."""
		new = {"terms_version" : version, "accepted_by" : user_id, "accepted_at" : func.now()}
		self._run(insert(TranscriptServers).values(server_id=server_id, **new).on_conflict_do_update(
			index_elements=[TranscriptServers.server_id], set_=new))

	def asked(self, server_id: int, version: int) -> None :
		self._run(update(TranscriptServers).where(TranscriptServers.server_id == server_id).values(asked_version=version))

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
		"""The file itself, encrypted (classes/tickets/TranscriptCrypto.py)."""
		with self.createsession() as session :
			return session.scalar(select(Transcript.html).where(Transcript.id == transcript_id))

	def has_images(self, server_id: int, number: int) -> bool | None :
		"""False if staff deleted this transcript's images. None if there's no transcript."""
		with self.createsession() as session :
			gone = session.scalar(select(Transcript.without_images).where(
				Transcript.server_id == server_id, Transcript.ticket_number == number))
			return None if gone is None else not gone

	def per_key(self) -> dict[str, int] :
		"""How many transcripts there are for each key, by its name."""
		with self.createsession() as session :
			return {key_id : number for key_id, number in session.execute(
				select(Transcript.key_id, func.count()).group_by(Transcript.key_id))}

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

	# == In the server's channel ==

	def remember_post(self, server_id: int, number: int, channel_id: int, message_id: int) -> None :
		"""A message has the file of this transcript. Does nothing if the transcript isn't stored."""
		self._run(insert(TranscriptPosts).from_select(
			["transcript_id", "channel_id", "message_id"],
			select(Transcript.id, literal(channel_id), literal(message_id)).where(
				Transcript.server_id == server_id, Transcript.ticket_number == number)))

	def posts(self, transcript_id: int) -> list[TranscriptPosts] :
		with self.createsession() as session :
			return list(session.scalars(select(TranscriptPosts).where(TranscriptPosts.transcript_id == transcript_id)
			                            .order_by(TranscriptPosts.id)))

	# == Deleting ==

	def delete(self, row: Transcript, **record) -> list[TranscriptPosts] | None :
		"""Deletes a transcript and saves who did it and why. The ticket never gets a new one. Returns the messages that have
		its file, or None if it was gone already."""
		with self.createsession() as session :
			posts = list(session.scalars(select(TranscriptPosts).where(TranscriptPosts.transcript_id == row.id)))
			if not session.execute(delete(Transcript).where(Transcript.id == row.id)).rowcount :
				return None
			session.execute(delete(Terms).where(Terms.ticket_id.in_(select(Tickets.id).where(
				Tickets.server_id == row.server_id, Tickets.number == row.ticket_number))))
			session.add(TranscriptDeletions(server_id=row.server_id, ticket_number=row.ticket_number, images_only=False, **record))
			self.commit(session)
			return posts

	def delete_images(self, row: Transcript, html: bytes, key_id: str, **record) -> bool :
		"""Stores the transcript without its images, and who deleted them and why. False if it was replaced meanwhile."""
		with self.createsession() as session :
			if not session.execute(update(Transcript).where(
					Transcript.id == row.id, Transcript.created_at == row.created_at, Transcript.size == row.size).values(
				html=html, size=len(html), key_id=key_id, without_images=True)).rowcount :
				return False
			session.add(TranscriptDeletions(server_id=row.server_id, ticket_number=row.ticket_number, images_only=True, **record))
			self.commit(session)
			return True

	def deletions(self, server_id: int, offset: int = 0, limit: int | None = None) -> tuple[list[TranscriptDeletions], int] :
		"""A page of who deleted what here, newest first, and how many there are in all."""
		mine = TranscriptDeletions.server_id == server_id
		with self.createsession() as session :
			return (list(session.scalars(select(TranscriptDeletions).where(mine).order_by(TranscriptDeletions.id.desc())
			                             .offset(offset).limit(limit))),
			        session.scalar(select(func.count()).select_from(TranscriptDeletions).where(mine)))

	def purge_deletions(self, days: int) -> int :
		return self._run(delete(TranscriptDeletions).where(TranscriptDeletions.deleted_at <= func.now() - timedelta(days=days)))

	# == Marks ==

	def mark(self, reasons: dict[int, str], days: int, user_id: int) -> None :
		"""Marks these transcripts: ID -> the reason, encrypted for that transcript."""
		with self.createsession() as session :
			for transcript_id, reason in reasons.items() :
				session.execute(update(Transcript).where(Transcript.id == transcript_id).values(
					marked_days=days, mark_reason=reason, marked_by=user_id, marked_at=func.now()))
			self.commit(session)

	def unmark(self, ids: list[int]) -> None :
		self._run(update(Transcript).where(Transcript.id.in_(ids)).values(
			marked_days=None, mark_reason=None, marked_by=None, marked_at=None))

	# == What expires ==

	def expiring(self, server_id: int, before: datetime) -> list[Transcript] :
		"""What goes before this moment, soonest first, without what was on a list with the same date already."""
		with self.createsession() as session :
			return list(session.scalars(select(Transcript).where(
				Transcript.server_id == server_id, Transcript.expires_at > func.now(), Transcript.expires_at < before,
				Transcript.listed_expiry.is_distinct_from(Transcript.expires_at)).order_by(
				Transcript.expires_at, Transcript.ticket_number)))

	def listed(self, server_id: int, ids: list[int], before: datetime) -> None :
		"""The owner got the list with these."""
		with self.createsession() as session :
			session.execute(update(Transcript).where(Transcript.id.in_(ids), Transcript.expires_at < before).values(
				listed_expiry=Transcript.expires_at))
			session.execute(update(TranscriptServers).where(TranscriptServers.server_id == server_id).values(listed_at=func.now()))
			self.commit(session)

	# == How long ==

	def settle(self, server_id: int, days: int, no_sooner_than: datetime, marks: bool,
	           ids: list[int] | None = None) -> list[tuple[datetime, bool]] :
		"""Applies the server's period to what it already has, or to these transcripts only. Returns those that now go sooner:
		the new date, and whether staff marked it. `marks`: whether marks count.

		Without a mark, a transcript never gets more time than its member was told. One that loses time never goes before
		`no_sooner_than`, and doing this again later doesn't move that date."""
		stays = func.least(Transcript.days, days)
		if marks :
			stays = func.greatest(stays, func.coalesce(Transcript.marked_days, 0))
		wanted = Transcript.created_at + stays * literal(timedelta(days=1))
		sooner = func.greatest(wanted, no_sooner_than)
		which = [Transcript.server_id == server_id, *([] if ids is None else [Transcript.id.in_(ids)])]
		with self.createsession() as session :
			session.execute(update(Transcript).where(*which, Transcript.expires_at < wanted).values(expires_at=wanted))
			changed = session.execute(update(Transcript).where(*which, Transcript.expires_at > sooner).values(
				expires_at=sooner).returning(Transcript.expires_at, Transcript.marked_days.is_not(None))).all()
			self.commit(session)
			return [tuple(row) for row in changed]

	def purge(self, days: int) -> int :
		"""Deletes what has expired, and whatever is older than any server may keep."""
		return self._run(delete(Transcript).where(or_(
			Transcript.expires_at <= func.now(), Transcript.created_at <= func.now() - timedelta(days=days))))
