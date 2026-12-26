"""What member standing looks at (section 15, runbook item 15-2): one function per signal.

Every signal is read, at the moment staff look, from what its own feature already keeps: cases and points (03), automod
infractions (03), solve credits (02), and Discord's own dates. Nothing here writes anything, and nothing is remembered.

Notes don't count as cases: they aren't a punishment, and staff also write good things in them.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

import discord
from sqlalchemy import select, union

from classes.automod import Infractions
from classes.moderation import Cases, Escalation
from data.enums.Cases import CaseSource, CaseType
from database.database import AutomodInfractions, ForumSolveCredits, ModCases
from database.transactions.EscalationTransactions import EscalationTransactions
from database.transactions.ForumCreditTransactions import ForumCreditTransactions
from database.transactions.GdprTransactions import GdprTransactions

HIT_DAYS = 30


@dataclass(frozen=True)
class CaseFact :
	"""What standing uses of a case. Never its reason."""
	kind: str
	escalated: bool
	at: datetime


@dataclass(frozen=True)
class Signals :
	"""Everything that is known about one member of one server, now."""
	now: datetime
	account_days: int
	here: bool | None  # None: Discord didn't say
	days_here: int | None  # None: not in the server, or no join date
	points: int
	first_step: int | None  # the lowest number of points with an escalation step
	kick_step: int | None  # the same for a kick
	cases: tuple[CaseFact, ...]  # newest first
	hits: int
	credits: int

	def cases_in(self, days: int) -> list[CaseFact] :
		"""The cases of the last so many days."""
		return [case for case in self.cases if case.at > self.now - timedelta(days=days)]


def _days(since: datetime, now: datetime) -> int :
	return max((now - since).days, 0)


def account_age(user_id: int, now: datetime) -> int :
	"""Days since the account was made, which is in its ID."""
	return _days(discord.utils.snowflake_time(user_id), now)


def time_here(member: discord.Member | None, now: datetime) -> int | None :
	"""Days since they last joined. None for someone who left or whose join date Discord doesn't give."""
	joined = member.joined_at if member is not None else None
	return _days(joined, now) if joined is not None else None


def points(guild_id: int, user_id: int) -> int :
	"""Their infraction points, which expire after 30 days."""
	return Escalation.active_points(guild_id, user_id)


def steps(guild_id: int) -> tuple[int | None, int | None] :
	"""At how many points the server's first escalation step is, and its first kick."""
	found = [step for step in EscalationTransactions().for_server(guild_id) if step.points > 0]
	return (min((step.points for step in found), default=None),
	        min((step.points for step in found if step.action == CaseType.KICK), default=None))


def cases(guild_id: int, user_id: int, since: datetime) -> tuple[CaseFact, ...] :
	"""Their warnings, timeouts and kicks after this moment, newest first, with the ones escalation made."""
	return tuple(CaseFact(case.type, case.source == CaseSource.ESCALATION, case.created_at)
	             for case in Cases.member_cases(guild_id, user_id, since) if case.type != CaseType.NOTE)


def automod_hits(guild_id: int, user_id: int, now: datetime) -> int :
	"""How often they broke an automod rule in the last 30 days."""
	return Infractions.count(guild_id, user_id, now - timedelta(days=HIT_DAYS))


def solve_credits(guild_id: int, user_id: int) -> int :
	"""How many forum posts they helped to solve."""
	return ForumCreditTransactions().count(guild_id, user_id)


def collect(guild_id: int, user_id: int, member: discord.Member | None, here: bool | None, days: int,
            now: datetime | None = None) -> Signals :
	"""All of them, with the cases of the last `days` days."""
	now = now or discord.utils.utcnow()
	first_step, kick_step = steps(guild_id)
	return Signals(now=now, account_days=account_age(user_id, now), here=here, days_here=time_here(member, now),
	               points=points(guild_id, user_id), first_step=first_step, kick_step=kick_step,
	               cases=cases(guild_id, user_id, now - timedelta(days=days)), hits=automod_hits(guild_id, user_id, now),
	               credits=solve_credits(guild_id, user_id))


def servers(user_id: int) -> set[int] :
	"""The servers that have a signal about them, also when they left."""
	return set(GdprTransactions().rows(union(
		select(ModCases.server_id).where(ModCases.member_id == user_id),
		select(AutomodInfractions.server_id).where(AutomodInfractions.member_id == user_id),
		select(ForumSolveCredits.server_id).where(ForumSolveCredits.helper_id == user_id))))
