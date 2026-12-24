import json
from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from database.database import StaffModeApproverGrants, StaffModePendingDeletes, StaffModeSessions, StaffModeState
from database.transactions.DatabaseTransactions import DatabaseTransactions

# A session's status. An approved request to extend another session is `approved`; the others are the session's own.
PENDING, DENIED, ACTIVE, ENDED, EXPIRED, REVOKED = "pending", "denied", "active", "ended", "expired", "revoked"
APPROVED = "approved"
OPEN = (PENDING, ACTIVE)
# What happens to a hidden channel.
WAITING, RESTORING, DELETING = "waiting", "restoring", "deleting"


class StaffModeTransactions(DatabaseTransactions) :
	"""Rows of the staff_mode tables. Use the code in classes/staffmode/ instead of this."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: nobody may be elevated without a record of it."""
		session.commit()

	def _change(self, statement) -> int :
		with self.createsession() as session :
			result = session.execute(statement)
			self.commit(session)
			return result.rowcount

	def _all(self, query) -> list :
		with self.createsession() as session :
			return list(session.scalars(query))

	# == What the bot keeps per server ==

	def state(self, server_id: int) -> StaffModeState | None :
		with self.createsession() as session :
			return session.get(StaffModeState, server_id)

	def save_state(self, server_id: int, **columns) -> None :
		self._change(insert(StaffModeState).values(server_id=server_id, **columns).on_conflict_do_update(
			index_elements=["server_id"], set_=columns))

	def servers(self) -> set[int] :
		"""Servers with a Staff mode role, or with something still open."""
		with self.createsession() as session :
			return {*session.scalars(select(StaffModeState.server_id).where(StaffModeState.role_id.is_not(None))),
			        *session.scalars(select(StaffModeSessions.server_id).where(StaffModeSessions.status == ACTIVE)),
			        *session.scalars(select(StaffModePendingDeletes.server_id))}

	# == Requests and sessions ==

	def add(self, server_id: int, member_id: int, reason: str, minutes: int, now: datetime,
	        extends_id: int | None = None) -> StaffModeSessions | None :
		"""Saves a request. None if this member has an open one, or a session, already."""
		with self.createsession() as session :
			row = StaffModeSessions(server_id=server_id, member_id=member_id, reason=reason, minutes=minutes,
			                        status=PENDING, requested_at=now, extends_id=extends_id)
			session.add(row)
			try :
				self.commit(session)
			except IntegrityError as e :
				if "_unique" not in str(e.orig) :
					raise
				return None
			return row

	def get(self, row_id: int) -> StaffModeSessions | None :
		with self.createsession() as session :
			return session.get(StaffModeSessions, row_id)

	def open_row(self, server_id: int, member_id: int) -> StaffModeSessions | None :
		"""The member's request or session, if there is one."""
		with self.createsession() as session :
			return session.scalar(select(StaffModeSessions).where(
				StaffModeSessions.server_id == server_id, StaffModeSessions.member_id == member_id,
				StaffModeSessions.extends_id.is_(None), StaffModeSessions.status.in_(OPEN)))

	def active(self, server_id: int) -> list[StaffModeSessions] :
		return self._all(select(StaffModeSessions).where(
			StaffModeSessions.server_id == server_id, StaffModeSessions.status == ACTIVE).order_by(StaffModeSessions.id))

	def pending(self, server_id: int) -> list[StaffModeSessions] :
		return self._all(select(StaffModeSessions).where(
			StaffModeSessions.server_id == server_id, StaffModeSessions.status == PENDING).order_by(StaffModeSessions.id))

	def pending_extension(self, session_id: int) -> StaffModeSessions | None :
		with self.createsession() as session :
			return session.scalar(select(StaffModeSessions).where(
				StaffModeSessions.extends_id == session_id, StaffModeSessions.status == PENDING))

	def answer(self, row_id: int, status: str, **columns) -> bool :
		"""Answers a request. Only the first answer counts: False if there was one already."""
		return self._change(update(StaffModeSessions).where(
			StaffModeSessions.id == row_id, StaffModeSessions.status == PENDING).values(status=status, **columns)) > 0

	def change(self, row_id: int, **columns) -> None :
		self._change(update(StaffModeSessions).where(StaffModeSessions.id == row_id).values(**columns))

	def delete(self, row_id: int) -> None :
		self._change(delete(StaffModeSessions).where(StaffModeSessions.id == row_id))

	def unfinished_messages(self, server_id: int) -> list[StaffModeSessions] :
		"""Requests that were answered, while there are still messages with buttons for them."""
		return self._all(select(StaffModeSessions).where(
			StaffModeSessions.server_id == server_id, StaffModeSessions.status != PENDING,
			StaffModeSessions.messages != "[]"))

	def finish(self, row_id: int, status: str, now: datetime, by: int | None, reason: str) -> StaffModeSessions | None :
		"""Ends a session. Returns its row as it is now, or None if it had ended already."""
		with self.createsession() as session :
			row = session.scalar(select(StaffModeSessions).where(
				StaffModeSessions.id == row_id, StaffModeSessions.status == ACTIVE).with_for_update())
			if row is None :
				return None
			row.status, row.ended_at, row.ended_by, row.end_reason = status, now, by, reason[:100]
			self.commit(session)
			return row

	def lengthen(self, row_id: int, minutes: int, now: datetime, most: timedelta) -> StaffModeSessions | None :
		"""Adds time to a session that still runs, up to `most` in total. None if that can't be done."""
		with self.createsession() as session :
			row = session.scalar(select(StaffModeSessions).where(
				StaffModeSessions.id == row_id, StaffModeSessions.status == ACTIVE,
				StaffModeSessions.ends_at > now).with_for_update())
			if row is None or row.ends_at + timedelta(minutes=minutes) > row.started_at + most :
				return None
			row.ends_at += timedelta(minutes=minutes)
			self.commit(session)
			return row

	def note(self, row_id: int, action: str, when: int, target: tuple[str, int] | None, most: int) -> None :
		"""Counts something the member did. `target` is kept too, for the first `most`: ("channel" or "role", its ID)."""
		with self.createsession() as session :
			row = session.scalar(select(StaffModeSessions).where(StaffModeSessions.id == row_id).with_for_update())
			if row is None :
				return
			actions = json.loads(row.actions)
			counts = actions.setdefault("counts", {})
			counts[action] = counts.get(action, 0) + 1
			if target and len(actions.setdefault("targets", [])) < most :
				actions["targets"].append([action, *target, when])
			row.actions = json.dumps(actions, separators=(",", ":"))
			self.commit(session)

	def touch(self, row_id: int, action: str, target: tuple[str, int] | None, most: int) -> None :
		"""Counts something else the member did. `target` is kept once per action, for the first `most`."""
		with self.createsession() as session :
			row = session.scalar(select(StaffModeSessions).where(StaffModeSessions.id == row_id).with_for_update())
			if row is None :
				return
			actions = json.loads(row.actions)
			counts, touched = actions.setdefault("counts", {}), actions.setdefault("touched", [])
			counts[action] = counts.get(action, 0) + 1
			if target and len(touched) < most and [action, *target] not in touched :
				touched.append([action, *target])
			row.actions = json.dumps(actions, separators=(",", ":"))
			self.commit(session)

	def recent(self, server_id: int, member_id: int, since: datetime) -> list[StaffModeSessions] :
		"""The member's sessions that run, or ended after `since`."""
		return self._all(select(StaffModeSessions).where(
			StaffModeSessions.server_id == server_id, StaffModeSessions.member_id == member_id,
			StaffModeSessions.started_at.is_not(None),
			or_(StaffModeSessions.status == ACTIVE, StaffModeSessions.ended_at > since)).order_by(StaffModeSessions.id))

	def add_message(self, row_id: int, channel_id: int, message_id: int) -> str | None :
		"""Remembers a message with buttons for a request. Returns the request's status now."""
		with self.createsession() as session :
			row = session.scalar(select(StaffModeSessions).where(StaffModeSessions.id == row_id).with_for_update())
			if row is None :
				return None
			row.messages = json.dumps([*json.loads(row.messages), [channel_id, message_id]])
			self.commit(session)
			return row.status

	def take_messages(self, row_id: int) -> list[list[int]] :
		"""The messages with buttons, which are then forgotten."""
		with self.createsession() as session :
			row = session.scalar(select(StaffModeSessions).where(StaffModeSessions.id == row_id).with_for_update())
			if row is None :
				return []
			found, row.messages = json.loads(row.messages), "[]"
			self.commit(session)
			return found

	def purge_older_than(self, cutoff: datetime) -> int :
		return self._change(delete(StaffModeSessions).where(
			StaffModeSessions.status.not_in(OPEN), StaffModeSessions.requested_at < cutoff))

	# == Approvers ==

	def grants(self, server_id: int) -> list[StaffModeApproverGrants] :
		return self._all(select(StaffModeApproverGrants).where(StaffModeApproverGrants.server_id == server_id))

	def grant(self, server_id: int, member_id: int, role_id: int) -> StaffModeApproverGrants | None :
		with self.createsession() as session :
			return session.get(StaffModeApproverGrants, (server_id, member_id, role_id))

	def add_grant(self, server_id: int, member_id: int, role_id: int, got_at: datetime | None) -> bool :
		"""Remembers since when. False if it was known: the first time counts."""
		return self._change(insert(StaffModeApproverGrants).values(
			server_id=server_id, member_id=member_id, role_id=role_id, got_at=got_at).on_conflict_do_nothing()) > 0

	def remove_grant(self, server_id: int, member_id: int, role_id: int) -> bool :
		return self._change(delete(StaffModeApproverGrants).where(
			StaffModeApproverGrants.server_id == server_id, StaffModeApproverGrants.member_id == member_id,
			StaffModeApproverGrants.role_id == role_id)) > 0

	def remove_role_grants(self, server_id: int, member_id: int | None = None, except_role: int | None = None) -> int :
		"""Forgets who has the approver role: everyone, one member, or everyone who has it from another role."""
		query = delete(StaffModeApproverGrants).where(
			StaffModeApproverGrants.server_id == server_id, StaffModeApproverGrants.role_id != 0)
		if member_id is not None :
			query = query.where(StaffModeApproverGrants.member_id == member_id)
		if except_role is not None :
			query = query.where(StaffModeApproverGrants.role_id != except_role)
		return self._change(query)

	# == Channels that are waiting to be deleted ==

	def hide(self, server_id: int, channel_id: int, by: int, now: datetime, delete_at: datetime,
	         overrides: str) -> StaffModePendingDeletes | None :
		"""Saves a channel that is about to be hidden. None if it is saved already."""
		with self.createsession() as session :
			row = StaffModePendingDeletes(server_id=server_id, channel_id=channel_id, hidden_by=by, hidden_at=now,
			                              delete_at=delete_at, overrides=overrides, state=WAITING)
			session.add(row)
			try :
				self.commit(session)
			except IntegrityError as e :
				if "channel_id" not in str(e.orig) :
					raise
				return None
			return row

	def hidden(self, server_id: int) -> list[StaffModePendingDeletes] :
		return self._all(select(StaffModePendingDeletes).where(
			StaffModePendingDeletes.server_id == server_id).order_by(StaffModePendingDeletes.id))

	def hidden_row(self, row_id: int) -> StaffModePendingDeletes | None :
		with self.createsession() as session :
			return session.get(StaffModePendingDeletes, row_id)

	def move_hidden(self, row_id: int, before: str, after: str) -> bool :
		"""Changes what happens to a hidden channel. False if something else is happening to it."""
		return self._change(update(StaffModePendingDeletes).where(
			StaffModePendingDeletes.id == row_id, StaffModePendingDeletes.state == before).values(state=after)) > 0

	def postpone_hidden(self, row_id: int, before: str, until: datetime) -> bool :
		"""It waits again, until then."""
		return self._change(update(StaffModePendingDeletes).where(
			StaffModePendingDeletes.id == row_id, StaffModePendingDeletes.state == before).values(
			state=WAITING, delete_at=until)) > 0

	def forget_hidden(self, row_id: int) -> None :
		self._change(delete(StaffModePendingDeletes).where(StaffModePendingDeletes.id == row_id))
