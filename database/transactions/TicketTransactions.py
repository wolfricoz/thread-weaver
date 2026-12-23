from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from database.database import TicketPanels, TicketTypes
from database.transactions.DatabaseTransactions import DatabaseTransactions


class TicketTransactions(DatabaseTransactions) :
	"""Rows of ticket_panels and ticket_types. Change them through classes/tickets."""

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

	def update_type(self, type_id: int, **columns) -> None :
		with self.createsession() as session :
			session.execute(update(TicketTypes).where(TicketTypes.id == type_id).values(**columns))
			self.commit(session)

	def delete_type(self, type_id: int) -> None :
		with self.createsession() as session :
			session.execute(delete(TicketTypes).where(TicketTypes.id == type_id))
			self.commit(session)
