"""Infraction points and escalation (section 03, runbook item 03-3).

Each case is worth points by its type (warning 1, timeout 2, kick 3; a server can change that). Nothing is stored:
points are counted from the member's cases of the last 30 days. When a new case takes the total to or past a step,
Cases.open_case() carries out the step's action as its own case, marked as an escalation.

Once per step, and never in a loop:
- A case reaches the steps between the total just before it and the total with it, so each step belongs to one case,
  also when two are made at the same moment (cases are saved one by one, in the order of their numbers).
- A case that passes several steps carries out only the highest.
- A kick that reaches a step does nothing more: the member is already gone.
- An escalation's own case is worth no points and is never checked for steps.
- When points expire or a case is deleted, the total drops, and climbing back to a step counts as reaching it again.

Notes are worth nothing. While the Moderation module is off nothing escalates; the cases still count later.
"""
from datetime import datetime, timedelta

import discord

from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from data.enums.Cases import CaseSource, CaseType
from database.database import EscalationSteps, ModCases
from database.transactions.CaseTransactions import CaseTransactions
from database.transactions.EscalationTransactions import EscalationTransactions
from resources.configs.ConfigMapping import ConfigMapping

EXPIRES = timedelta(days=30)
MAX_POINTS = 100
MAX_STEPS = 10

POINT_KEYS = {
	CaseType.WARN    : ConfigMapping.POINTS_WARN,
	CaseType.TIMEOUT : ConfigMapping.POINTS_TIMEOUT,
	CaseType.KICK    : ConfigMapping.POINTS_KICK,
}
DEFAULT_POINTS = {CaseType.WARN : 1, CaseType.TIMEOUT : 2, CaseType.KICK : 3}


def points_per_type(guild_id: int) -> dict[CaseType, int] :
	stored = ConfigData().get_guild(guild_id)
	found = {}
	for kind, key in POINT_KEYS.items() :
		# Read as stored: get_key() turns 0 and 1 into False and True.
		value = str(stored.get(key, "")).strip()
		found[kind] = min(int(value), MAX_POINTS) if value.isdecimal() else DEFAULT_POINTS[kind]
	return found


def active_points(guild_id: int, member_id: int) -> int :
	"""The points a member has now, from their cases of the last 30 days."""
	return _count(guild_id, member_id, discord.utils.utcnow())


def _count(guild_id: int, member_id: int, at: datetime, up_to: int | None = None) -> int :
	points = points_per_type(guild_id)
	cases = CaseTransactions().count_types(guild_id, member_id, at - EXPIRES, up_to)
	return sum(points.get(kind, 0) * count for kind, count in cases.items())


def step_reached(case: ModCases) -> EscalationSteps | None :
	"""The step this new case reaches, if any: the highest one if it passes several."""
	if case.source == CaseSource.ESCALATION or not Modules.is_enabled(case.server_id, Modules.MODERATION) :
		return None
	worth = points_per_type(case.server_id).get(case.type, 0)
	steps = EscalationTransactions().for_server(case.server_id) if worth else []
	if not steps :
		return None
	total = _count(case.server_id, case.member_id, case.created_at, case.number)
	reached = [step for step in steps if total - worth < step.points <= total]
	return max(reached, key=lambda step : step.points, default=None)
