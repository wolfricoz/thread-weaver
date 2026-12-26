"""Server networks: groups of servers with one owner (database/database.py, ServerNetworks). The rules are Banwatch's.

A network has a home server, whose premium covers the whole network, and members; the home server is a member too. A
server is in one network at most. Who owns the servers is checked by classes/networks/Networks.py, not here.
"""
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from database.database import ServerNetworkMembers, ServerNetworks
from database.transactions.DatabaseTransactions import DatabaseTransactions

# The most servers in one network, the home server included.
MAX_MEMBERS = 25


class NetworkError(Exception) :
	"""A change to a network that isn't possible. The message is for whoever asked."""


class NetworkTransactions(DatabaseTransactions) :
	"""Creates, reads and changes networks and their servers. A write that fails raises."""

	def create(self, name: str, owner_id: int, home_server_id: int, added_by: int) -> ServerNetworks :
		"""Makes a network with this server as its home and first member."""
		try :
			with self.createsession() as session, session.begin() :
				if self._membership(session, home_server_id) is not None :
					raise NetworkError("This server is already in a network.")
				network = ServerNetworks(name=name, owner_id=owner_id, home_server_id=home_server_id)
				session.add(network)
				session.flush()
				session.add(ServerNetworkMembers(network_id=network.id, server_id=home_server_id, added_by=added_by))
		except IntegrityError :  # someone else was first
			raise NetworkError("This server is already in a network.") from None
		return self.get(network.id)

	def get(self, network_id: int) -> ServerNetworks | None :
		with self.createsession() as session :
			return session.get(ServerNetworks, network_id)

	def all(self) -> list[ServerNetworks] :
		with self.createsession() as session :
			return list(session.scalars(select(ServerNetworks).order_by(ServerNetworks.id)))

	def for_server(self, server_id: int) -> ServerNetworks | None :
		"""The network this server is in, or None."""
		with self.createsession() as session :
			return session.scalar(select(ServerNetworks).join(
				ServerNetworkMembers, ServerNetworkMembers.network_id == ServerNetworks.id)
			                      .where(ServerNetworkMembers.server_id == server_id))

	def member_ids(self, network_id: int) -> list[int] :
		"""The network's servers: the home server first, then in the order they were added."""
		with self.createsession() as session :
			return list(session.scalars(
				select(ServerNetworkMembers.server_id)
				.join(ServerNetworks, ServerNetworks.id == ServerNetworkMembers.network_id)
				.where(ServerNetworks.id == network_id)
				.order_by(ServerNetworkMembers.server_id != ServerNetworks.home_server_id, ServerNetworkMembers.id)))

	def add_member(self, network_id: int, server_id: int, added_by: int) -> None :
		try :
			with self.createsession() as session, session.begin() :
				# Locked, so two servers can't both take the last place.
				if session.get(ServerNetworks, network_id, with_for_update=True) is None :
					raise NetworkError("That network no longer exists.")
				current = self._membership(session, server_id)
				if current is not None :
					raise NetworkError("That server is already in this network." if current.network_id == network_id else
					                   "That server is already in another network. It has to leave that one first.")
				count = session.scalar(select(func.count()).select_from(ServerNetworkMembers)
				                       .where(ServerNetworkMembers.network_id == network_id))
				if count >= MAX_MEMBERS :
					raise NetworkError(f"A network holds at most {MAX_MEMBERS} servers.")
				session.add(ServerNetworkMembers(network_id=network_id, server_id=server_id, added_by=added_by))
		except IntegrityError :
			raise NetworkError("That server is already in a network.") from None

	def remove_member(self, network_id: int, server_id: int) -> bool :
		"""Takes a server out of this network. False if it wasn't in it. The home server can't leave its network."""
		with self.createsession() as session, session.begin() :
			member = self._membership(session, server_id)
			if member is None or member.network_id != network_id :
				return False
			if session.get(ServerNetworks, network_id).home_server_id == server_id :
				raise NetworkError("The home server can't leave its network. Delete the network instead.")
			session.delete(member)
			return True

	def delete(self, network_id: int) -> bool :
		"""Deletes the network; its members go with it."""
		with self.createsession() as session, session.begin() :
			network = session.get(ServerNetworks, network_id)
			if network is None :
				return False
			session.delete(network)
			return True

	@staticmethod
	def _membership(session, server_id: int) -> ServerNetworkMembers | None :
		return session.scalar(select(ServerNetworkMembers).where(ServerNetworkMembers.server_id == server_id))
