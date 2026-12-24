from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from database.database import TicketCounters, TicketPanels, TicketTypes, Tickets
from database.transactions.DatabaseTransactions import DatabaseTransactions


# A ticket that has no thread after this long never got one: the bot stopped halfway.
UNFINISHED = timedelta(minutes=10)


class TicketTransactions(DatabaseTransactions) :
	"""Rows of ticket_panels, ticket_types and tickets. Change them through classes/tickets."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: staff must not be told that something was saved."""
		session.commit()

	# == Panels ==

	def add_panel(self, server_id: int, **columns) -> TicketPanels :
		with self.createsession() as session :
			panel = TicketPanels(server_id=server_id, **columns)
			session.add(panel)
			self.commit(session)
			return panel

	def panel(self, panel_id: int) -> TicketPanels | None :
		with self.createsession() as session :
			return session.get(TicketPanels, panel_id)

	def panels(self, server_id: int) -> list[TicketPanels] :
		"""The server's panels, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(TicketPanels).where(TicketPanels.server_id == server_id)
			                            .order_by(TicketPanels.id)))

	def update_panel(self, panel_id: int, **columns) -> None :
		with self.createsession() as session :
			session.execute(update(TicketPanels).where(TicketPanels.id == panel_id).values(**columns))
			self.commit(session)

	def delete_panel(self, panel_id: int) -> None :
		"""Removes the panel with its types. Modmail stays: members can also open it with a DM."""
		with self.createsession() as session :
			session.execute(delete(TicketTypes).where(TicketTypes.panel_id == panel_id, TicketTypes.contact.is_(False)))
			session.execute(delete(TicketPanels).where(TicketPanels.id == panel_id))
			self.commit(session)

	def panels_with_embed(self, server_id: int, embed_id: int) -> list[str] :
		"""The names of the panels that show this embed."""
		with self.createsession() as session :
			return [f"#{panel_id}" for panel_id in session.scalars(select(TicketPanels.id).where(
				TicketPanels.server_id == server_id, TicketPanels.embed_id == embed_id).order_by(TicketPanels.id))]

	# == Types ==

	def add_type(self, server_id: int, **columns) -> TicketTypes | None :
		"""None if the server has a type with this name, or already has modmail and this is modmail too."""
		with self.createsession() as session :
			kind = TicketTypes(server_id=server_id, **columns)
			session.add(kind)
			try :
				self.commit(session)
			except IntegrityError :
				return None
			return kind

	def type(self, type_id: int | None) -> TicketTypes | None :
		with self.createsession() as session :
			return None if type_id is None else session.get(TicketTypes, type_id)

	def types(self, server_id: int, panel_id: int | None = None) -> list[TicketTypes] :
		"""The server's types, or one panel's, in the order they were added."""
		query = select(TicketTypes).where(TicketTypes.server_id == server_id).order_by(TicketTypes.id)
		with self.createsession() as session :
			return list(session.scalars(query if panel_id is None else query.where(TicketTypes.panel_id == panel_id)))

	def type_by_name(self, server_id: int, name: str) -> TicketTypes | None :
		"""Upper and lower case don't matter."""
		with self.createsession() as session :
			return session.scalar(select(TicketTypes).where(
				TicketTypes.server_id == server_id, func.lower(TicketTypes.name) == name.lower()))

	def contact_type(self, server_id: int) -> TicketTypes | None :
		"""The server's modmail, if it has it."""
		with self.createsession() as session :
			return session.scalar(select(TicketTypes).where(TicketTypes.server_id == server_id, TicketTypes.contact))

	def contact_types(self) -> list[TicketTypes] :
		"""The modmail of every server that has it."""
		with self.createsession() as session :
			return list(session.scalars(select(TicketTypes).where(TicketTypes.contact)))

	def update_type(self, type_id: int, **columns) -> None :
		with self.createsession() as session :
			session.execute(update(TicketTypes).where(TicketTypes.id == type_id).values(**columns))
			self.commit(session)

	def delete_type(self, type_id: int) -> None :
		with self.createsession() as session :
			session.execute(delete(TicketTypes).where(TicketTypes.id == type_id))
			self.commit(session)

	# == Tickets ==

	def open(self, server_id: int, type_id: int, opener_id: int, source: str) -> Tickets | None :
		"""Saves a new ticket with the server's next number. None if the member already has an open one of this type:
		the database refuses the second, also when both come at the same moment."""
		self.discard_unfinished()
		with self.createsession() as session :
			number = session.scalar(
				insert(TicketCounters).values(server_id=server_id, last_number=1)
				.on_conflict_do_update(index_elements=[TicketCounters.server_id],
				                       set_={"last_number" : TicketCounters.last_number + 1})
				.returning(TicketCounters.last_number))
			ticket = Tickets(server_id=server_id, number=number, type_id=type_id, opener_id=opener_id, source=source)
			session.add(ticket)
			try :
				self.commit(session)
			except IntegrityError :
				return None
			return ticket

	def discard(self, ticket_id: int) -> None :
		"""Forgets a ticket whose thread couldn't be made."""
		with self.createsession() as session :
			session.execute(delete(Tickets).where(Tickets.id == ticket_id))
			self.commit(session)

	def discard_unfinished(self) -> int :
		with self.createsession() as session :
			result = session.execute(delete(Tickets).where(
				Tickets.thread_id.is_(None), Tickets.closed_at.is_(None), Tickets.opened_at < func.now() - UNFINISHED))
			self.commit(session)
			return result.rowcount

	def get(self, ticket_id: int) -> Tickets | None :
		with self.createsession() as session :
			return session.get(Tickets, ticket_id)

	def by_thread(self, thread_id: int) -> Tickets | None :
		with self.createsession() as session :
			return session.scalar(select(Tickets).where(Tickets.thread_id == thread_id))

	def by_number(self, server_id: int, number: int) -> Tickets | None :
		with self.createsession() as session :
			return session.scalar(select(Tickets).where(Tickets.server_id == server_id, Tickets.number == number))

	def open_of(self, opener_id: int, type_id: int) -> Tickets | None :
		"""The member's open ticket of this type."""
		with self.createsession() as session :
			return session.scalar(select(Tickets).where(
				Tickets.opener_id == opener_id, Tickets.type_id == type_id, Tickets.closed_at.is_(None)))

	def open_for(self, server_id: int) -> list[Tickets] :
		"""The server's open tickets that have a thread, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(Tickets).where(
				Tickets.server_id == server_id, Tickets.closed_at.is_(None), Tickets.thread_id.is_not(None)).order_by(
				Tickets.id)))

	def open_contacts(self, opener_id: int) -> list[Tickets] :
		"""The member's open modmail conversations on all servers, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(Tickets).where(
				Tickets.opener_id == opener_id, Tickets.source == "modmail", Tickets.closed_at.is_(None),
				Tickets.thread_id.is_not(None)).order_by(Tickets.id)))

	def count_open(self, type_id: int) -> int :
		with self.createsession() as session :
			return session.scalar(select(func.count()).select_from(Tickets).where(
				Tickets.type_id == type_id, Tickets.closed_at.is_(None)))

	def update(self, ticket_id: int, **columns) -> None :
		with self.createsession() as session :
			session.execute(update(Tickets).where(Tickets.id == ticket_id).values(**columns))
			self.commit(session)

	def touch(self, thread_id: int, at: datetime) -> bool :
		"""Someone wrote in this thread: the ladder for quiet tickets starts over. False if it's no open ticket."""
		with self.createsession() as session :
			result = session.execute(update(Tickets).where(Tickets.thread_id == thread_id, Tickets.closed_at.is_(None))
			                         .values(last_activity_at=at, nudge_stage=0, nudged_at=None))
			self.commit(session)
			return result.rowcount > 0

	def close(self, ticket_id: int, closed_by: int | None, reason: str | None) -> bool :
		"""False if it was closed already."""
		with self.createsession() as session :
			result = session.execute(update(Tickets).where(Tickets.id == ticket_id, Tickets.closed_at.is_(None)).values(
				closed_at=func.now(), closed_by=closed_by, close_reason=reason))
			self.commit(session)
			return result.rowcount > 0

	def reopen(self, ticket_id: int) -> bool :
		"""False if the ticket isn't closed, or the member has another open one of the same type by now."""
		with self.createsession() as session :
			try :
				result = session.execute(update(Tickets).where(Tickets.id == ticket_id, Tickets.closed_at.is_not(None)).values(
					closed_at=None, closed_by=None, close_reason=None, last_activity_at=func.now(), nudge_stage=0,
					nudged_at=None))
				self.commit(session)
			except IntegrityError :
				return False
			return result.rowcount > 0

	def claim(self, ticket_id: int, staff_id: int) -> bool :
		"""False if someone else has it, or it's closed. Two at once: the first one gets it."""
		return self._set_claim(staff_id, Tickets.id == ticket_id, Tickets.claimed_by.is_(None), Tickets.closed_at.is_(None))

	def unclaim(self, ticket_id: int, staff_id: int) -> bool :
		"""False if this person doesn't have the ticket any more, or it's closed."""
		return self._set_claim(None, Tickets.id == ticket_id, Tickets.claimed_by == staff_id, Tickets.closed_at.is_(None))

	def _set_claim(self, staff_id: int | None, *where) -> bool :
		with self.createsession() as session :
			result = session.execute(update(Tickets).where(*where).values(claimed_by=staff_id))
			self.commit(session)
			return result.rowcount > 0

	def purge_closed(self, days: int) -> int :
		"""Deletes the records of tickets that closed over `days` ago."""
		with self.createsession() as session :
			result = session.execute(delete(Tickets).where(
				Tickets.closed_at < datetime.now(timezone.utc) - timedelta(days=days)))
			self.commit(session)
			return result.rowcount
