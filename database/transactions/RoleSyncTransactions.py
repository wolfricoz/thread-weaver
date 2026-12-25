from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from database.database import RoleSyncPairs, ServerNetworkMembers
from database.transactions.DatabaseTransactions import DatabaseTransactions
from database.transactions.NetworkTransactions import NetworkError

# The most role pairs for one server of a network.
MAX_PAIRS = 25


class RoleSyncTransactions(DatabaseTransactions) :
	"""Rows of role_sync_pairs. See classes/networks/RoleSync.py. A write that fails raises."""

	def for_network(self, network_id: int) -> list[RoleSyncPairs] :
		return self._rows(RoleSyncPairs.network_id == network_id)

	def for_target(self, network_id: int, server_id: int) -> list[RoleSyncPairs] :
		"""The pairs that give roles in this server."""
		return self._rows(RoleSyncPairs.network_id == network_id, RoleSyncPairs.target_server_id == server_id)

	def _rows(self, *where) -> list[RoleSyncPairs] :
		with self.createsession() as session :
			return list(session.scalars(select(RoleSyncPairs).where(*where).order_by(RoleSyncPairs.id)))

	def add(self, network_id: int, home_role_id: int, target_server_id: int, target_role_id: int,
	        created_by: int) -> RoleSyncPairs :
		try :
			with self.createsession() as session, session.begin() :
				# Locked, so two pairs can't both take the last place, and the server can't leave in between.
				member = session.scalar(select(ServerNetworkMembers).where(
					ServerNetworkMembers.server_id == target_server_id, ServerNetworkMembers.network_id == network_id)
				                        .with_for_update())
				if member is None :
					raise NetworkError("That server isn't in this network.")
				count = session.scalar(select(func.count()).select_from(RoleSyncPairs)
				                       .where(RoleSyncPairs.target_server_id == target_server_id))
				if count >= MAX_PAIRS :
					raise NetworkError(f"A server can have at most {MAX_PAIRS} role pairs.")
				pair = RoleSyncPairs(network_id=network_id, home_role_id=home_role_id, target_server_id=target_server_id,
				                     target_role_id=target_role_id, created_by=created_by)
				session.add(pair)
		except IntegrityError :
			raise NetworkError("These two roles are a pair already.") from None
		return pair

	def remove(self, network_id: int, pair_id: int) -> RoleSyncPairs | None :
		"""Deletes a pair of this network. Returns what it was, or None if there is no such pair."""
		with self.createsession() as session, session.begin() :
			pair = session.scalar(select(RoleSyncPairs).where(RoleSyncPairs.id == pair_id,
			                                                  RoleSyncPairs.network_id == network_id))
			if pair is not None :
				session.delete(pair)
			return pair

	def forget_role(self, role_id: int) -> int :
		"""Deletes every pair with this role, which was deleted on Discord. Returns how many."""
		with self.createsession() as session, session.begin() :
			return session.execute(delete(RoleSyncPairs).where(
				or_(RoleSyncPairs.home_role_id == role_id, RoleSyncPairs.target_role_id == role_id))).rowcount
