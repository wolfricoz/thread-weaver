import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from data.enums.Cases import CaseSource
from database.database import ModCaseCounters, ModCaseEdits, ModCases
from database.transactions.DatabaseTransactions import DatabaseTransactions

# How evidence names a ticket: "ticket #12", "Ticket 12", "ticket-12.html".
TICKET = re.compile(r"\bticket(?:\s+(?:number|nr\.?|no\.?))?[\s-]*#?\s*(\d{1,18})(?!\d)", re.IGNORECASE)


class CaseTransactions(DatabaseTransactions) :
	"""Rows of mod_cases and mod_case_edits. Open cases through classes/moderation/Cases.py instead."""

	def commit(self, session) :
		"""Raises when the write fails, unlike the base class: staff must never be told of a case that isn't there."""
		session.commit()

	def add(self, server_id: int, **columns) -> ModCases :
		"""Saves a case with the server's next number.

		The counter row stays locked until the case is saved. So two cases made at the same moment get different
		numbers, and a case is only ever saved after every case with a lower number (Escalation.py relies on that).
		A deleted case's number isn't used again."""
		with self.createsession() as session :
			number = session.scalar(
				insert(ModCaseCounters).values(server_id=server_id, last_number=1)
				.on_conflict_do_update(index_elements=[ModCaseCounters.server_id],
				                       set_={"last_number" : ModCaseCounters.last_number + 1})
				.returning(ModCaseCounters.last_number))
			case = ModCases(server_id=server_id, number=number, **columns)
			session.add(case)
			self.commit(session)
			return case

	def get(self, server_id: int, number: int) -> ModCases | None :
		with self.createsession() as session :
			return session.scalar(select(ModCases).where(ModCases.server_id == server_id, ModCases.number == number))

	def tickets_named(self, server_id: int) -> set[int] :
		"""The numbers of the tickets that the evidence of the server's cases names, such as "ticket #12"."""
		with self.createsession() as session :
			texts = session.scalars(select(ModCases.evidence).where(ModCases.server_id == server_id,
			                                                        ModCases.evidence.icontains("ticket"))).all()
		return {int(number) for text in texts for number in TICKET.findall(text)}

	def for_member(self, member_id: int, server_id: int | None = None, since: datetime | None = None) -> list[ModCases] :
		"""A member's cases, newest first: on one server, or without one on every server."""
		query = select(ModCases).where(ModCases.member_id == member_id)
		if server_id is not None :
			query = query.where(ModCases.server_id == server_id)
		if since is not None :
			query = query.where(ModCases.created_at > since)
		with self.createsession() as session :
			return list(session.scalars(query.order_by(ModCases.created_at.desc(), ModCases.id.desc())))

	def count_types(self, server_id: int, member_id: int, since: datetime, up_to: int | None = None) -> dict[str, int] :
		"""How many cases of each type a member has since then, without the escalations' own cases. up_to: only cases
		with at most this number."""
		query = (select(ModCases.type, func.count()).group_by(ModCases.type)
		         .where(ModCases.server_id == server_id, ModCases.member_id == member_id, ModCases.created_at > since,
		                ModCases.source != CaseSource.ESCALATION))
		if up_to is not None :
			query = query.where(ModCases.number <= up_to)
		with self.createsession() as session :
			return {kind : count for kind, count in session.execute(query)}

	def set_reason(self, case_id: int, editor_id: int, reason: str) -> bool :
		"""Changes the reason and keeps the old one. False if the case is gone."""
		with self.createsession() as session :
			case = session.get(ModCases, case_id, with_for_update=True)
			if case is None :
				return False
			session.add(ModCaseEdits(case_id=case_id, editor_id=editor_id, old_reason=case.reason))
			case.reason = reason
			self.commit(session)
			return True

	def add_evidence(self, case_id: int, evidence: str) -> bool :
		"""Adds a line of evidence. False if the case is gone."""
		with self.createsession() as session :
			case = session.get(ModCases, case_id, with_for_update=True)
			if case is None :
				return False
			case.evidence = f"{case.evidence}\n{evidence}" if case.evidence else evidence
			self.commit(session)
			return True

	def edits(self, case_id: int) -> list[ModCaseEdits] :
		"""The case's earlier reasons, oldest first."""
		with self.createsession() as session :
			return list(session.scalars(select(ModCaseEdits).where(ModCaseEdits.case_id == case_id)
			                            .order_by(ModCaseEdits.id)))

	def delete(self, server_id: int, number: int) -> bool :
		"""Removes the case and its earlier reasons for good."""
		with self.createsession() as session :
			result = session.execute(delete(ModCases).where(ModCases.server_id == server_id, ModCases.number == number))
			self.commit(session)
			return result.rowcount > 0

	def purge_older_than(self, days: int) -> int :
		"""Deletes cases opened over `days` ago, whatever happened to them since. Their earlier reasons and the automod
		infractions that led to them go with them. The counter stays, so their numbers aren't used again."""
		with self.createsession() as session :
			result = session.execute(delete(ModCases).where(
				ModCases.created_at < datetime.now(timezone.utc) - timedelta(days=days)))
			self.commit(session)
			return result.rowcount
