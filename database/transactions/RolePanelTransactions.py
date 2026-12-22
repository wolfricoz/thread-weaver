from sqlalchemy import delete, or_, select, update

from database.database import RolePanelOptions, RolePanels
from database.transactions.DatabaseTransactions import DatabaseTransactions


class RolePanelTransactions(DatabaseTransactions) :
	"""Rows of role_panels and role_panel_options. Change them through classes/roles/RolePanels.py."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: a role that is still on a panel must not look removed."""
		session.commit()

	def create(self, server_id: int, **columns) -> RolePanels :
		with self.createsession() as session :
			panel = RolePanels(server_id=server_id, **columns)
			session.add(panel)
			self.commit(session)
			return panel

	def get(self, panel_id: int) -> RolePanels | None :
		with self.createsession() as session :
			return session.get(RolePanels, panel_id)

	def for_server(self, server_id: int) -> list[RolePanels] :
		"""The server's panels, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(RolePanels).where(RolePanels.server_id == server_id)
			                            .order_by(RolePanels.id)))

	def with_role(self, server_id: int, role_id: int) -> list[RolePanels] :
		"""The panels that hand out this role, or need it."""
		listed = select(RolePanelOptions.panel_id).where(RolePanelOptions.role_id == role_id)
		with self.createsession() as session :
			return list(session.scalars(select(RolePanels).where(
				RolePanels.server_id == server_id,
				or_(RolePanels.required_role_id == role_id, RolePanels.id.in_(listed))).order_by(RolePanels.id)))

	def update(self, panel_id: int, **columns) -> None :
		with self.createsession() as session :
			session.execute(update(RolePanels).where(RolePanels.id == panel_id).values(**columns))
			self.commit(session)

	def delete(self, panel_id: int) -> None :
		"""Removes the panel; its options go with it."""
		with self.createsession() as session :
			session.execute(delete(RolePanels).where(RolePanels.id == panel_id))
			self.commit(session)

	def options(self, panel_id: int) -> list[RolePanelOptions] :
		"""The panel's roles, in order."""
		with self.createsession() as session :
			return self._options(session, panel_id)

	def put_option(self, panel_id: int, role_id: int, position: int | None = None, **look) -> None :
		"""Adds a role, or changes how it looks and where it stands. A new role goes last without a position."""
		with self.createsession() as session :
			options = self._options(session, panel_id)
			option = next((o for o in options if o.role_id == role_id), None)
			if option is None :
				option = RolePanelOptions(panel_id=panel_id, role_id=role_id)
				session.add(option)
				options.append(option)
			for column, value in look.items() :
				setattr(option, column, value)
			if position is not None :
				options.remove(option)
				options.insert(position - 1, option)
			self._number(options)
			self.commit(session)

	def remove_option(self, panel_id: int, option_id: int) -> None :
		with self.createsession() as session :
			options = self._options(session, panel_id)
			for option in [o for o in options if o.id == option_id] :
				options.remove(option)
				session.delete(option)
			self._number(options)
			self.commit(session)

	@staticmethod
	def _options(session, panel_id: int) -> list[RolePanelOptions] :
		return list(session.scalars(select(RolePanelOptions).where(RolePanelOptions.panel_id == panel_id)
		                            .order_by(RolePanelOptions.position, RolePanelOptions.id)))

	@staticmethod
	def _number(options: list[RolePanelOptions]) -> None :
		for number, option in enumerate(options, start=1) :
			option.position = number
