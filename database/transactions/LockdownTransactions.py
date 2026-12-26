from collections.abc import Collection

from sqlalchemy import delete, select, update

from database.database import Lockdowns, LockdownSnapshots
from database.transactions.DatabaseTransactions import DatabaseTransactions


class LockdownTransactions(DatabaseTransactions) :
	"""Rows of lockdowns and lockdown_snapshots. Use classes/safety/Lockdown.py instead of this."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: nothing may be locked that isn't saved."""
		session.commit()

	# == Emergencies for the whole server ==

	def get(self, server_id: int, reason: str) -> Lockdowns | None :
		with self.createsession() as session :
			return session.get(Lockdowns, (server_id, reason))

	def for_server(self, server_id: int) -> list[Lockdowns] :
		with self.createsession() as session :
			return list(session.scalars(select(Lockdowns).where(Lockdowns.server_id == server_id)))

	def begin(self, server_id: int, reason: str, cause: str, state: str) -> bool :
		"""Saves that it's on. One that was on already keeps its cause and start. Returns whether it's new."""
		with self.createsession() as session :
			row = session.get(Lockdowns, (server_id, reason))
			if row is None :
				session.add(Lockdowns(server_id=server_id, reason=reason, cause=cause, state=state))
			else :
				row.state = state
			self.commit(session)
			return row is None

	def change(self, server_id: int, reason: str, **columns) -> None :
		with self.createsession() as session :
			session.execute(update(Lockdowns).where(Lockdowns.server_id == server_id, Lockdowns.reason == reason)
			                .values(**columns))
			self.commit(session)

	def end(self, server_id: int, reason: str) -> None :
		with self.createsession() as session :
			session.execute(delete(Lockdowns).where(Lockdowns.server_id == server_id, Lockdowns.reason == reason))
			self.commit(session)

	# == Channels ==

	def channels(self, server_id: int) -> list[LockdownSnapshots] :
		"""Every saved channel of the server, for all reasons."""
		with self.createsession() as session :
			return list(session.scalars(select(LockdownSnapshots).where(LockdownSnapshots.server_id == server_id)
			                            .order_by(LockdownSnapshots.id)))

	def hold(self, server_id: int, reason: str, current: dict[int, str], to_change: Collection[int], locking: str,
	         locked: str) -> list[int] :
		"""Saves channels before a lock. Returns the ids of those that weren't saved for this reason yet.

		`current` maps channel ids to their overrides now, `to_change` are the ones that aren't read-only yet. A saved state
		is never replaced, and a channel that is locked for another reason too gets a copy of what was saved then.
		"""
		added = []
		with self.createsession() as session :
			saved: dict[int, dict[str, LockdownSnapshots]] = {}
			for row in session.scalars(select(LockdownSnapshots).where(LockdownSnapshots.server_id == server_id)) :
				saved.setdefault(row.channel_id, {})[row.reason] = row
			for channel_id, now in current.items() :
				rows, state = saved.get(channel_id, {}), locking if channel_id in to_change else locked
				if reason in rows :
					rows[reason].state = state
				else :
					original = next(iter(rows.values())).overwrites if rows else now
					session.add(LockdownSnapshots(server_id=server_id, channel_id=channel_id, reason=reason, state=state,
					                              overwrites=original))
					added.append(channel_id)
			self.commit(session)
		return added

	def add(self, server_id: int, channels: dict[int, tuple[str, Collection[str]]], state: str) -> None :
		"""Saves channels that are locked already: channel id -> the overrides to restore, and the reasons. What was saved
		for a channel and reason before stays."""
		with self.createsession() as session :
			there = {(row.channel_id, row.reason) for row in session.scalars(
				select(LockdownSnapshots).where(LockdownSnapshots.server_id == server_id))}
			for channel_id, (overwrites, reasons) in channels.items() :
				for reason in sorted(reasons) :
					if (channel_id, reason) not in there :
						session.add(LockdownSnapshots(server_id=server_id, channel_id=channel_id, reason=reason, state=state,
						                              overwrites=overwrites))
			self.commit(session)

	def set_state(self, server_id: int, reason: str, channel_ids: Collection[int], state: str) -> None :
		with self.createsession() as session :
			session.execute(update(LockdownSnapshots).where(
				LockdownSnapshots.server_id == server_id, LockdownSnapshots.reason == reason,
				LockdownSnapshots.channel_id.in_(list(channel_ids))).values(state=state))
			self.commit(session)

	def remove(self, server_id: int, reason: str, channel_ids: Collection[int]) -> None :
		"""Forgets the saved state of these channels, once they are restored."""
		with self.createsession() as session :
			session.execute(delete(LockdownSnapshots).where(
				LockdownSnapshots.server_id == server_id, LockdownSnapshots.reason == reason,
				LockdownSnapshots.channel_id.in_(list(channel_ids))))
			self.commit(session)
