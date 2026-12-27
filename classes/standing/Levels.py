"""Member standing: seven levels, worked out from the signals in Signals.py (section 15, runbook items 15-3 and 15-5).

Standing is information for staff. Nothing in the bot may act on it, it is never stored, and the member never sees it on
the server: they get it with /gdpr data. Everything that shows it goes through here:

	if available(guild.id) :
		standing = await standing_of(guild, user_id)     # with Banwatch's count, if the server wants it
		standing.title, standing.breakdown()          # the level, and every signal with the rule that decided

How a level is chosen:
- The bad levels come first, from worst to best: Repeat offender, Concern, Watch. The first that matches counts.
- Otherwise a member climbs from Neutral: Good standing, Outstanding, Pillar of the community. Each level also needs the
  ones before it, so odd thresholds never make a high level easier than a lower one.
- Bans in other servers come last, and weigh less: they lower the level by one step at most, however many there are, and
  never below Watch. Someone who has been here for 6 months without a case in 90 days isn't lowered at all.

The thresholds are config keys. The dashboard can write anything there, so a value that makes no sense counts as not set.
While the review of this feature isn't approved (classes/gdpr/Pending.py), nothing here is worked out. Neither is it for a
member who objected and whose standing the bot's owner switched off (/dev standing): standing_of() raises Objected.
"""
import logging
from dataclasses import dataclass, replace
from enum import IntEnum

import discord

from classes.banwatch import BanWatch
from classes.gdpr import Pending
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.moderation import Escalation
from classes.standing import Signals
from data.enums.Cases import CaseType
from database.transactions.StandingTransactions import StandingTransactions
from resources.configs.ConfigMapping import ConfigMapping

FEATURE = "standing"
# Its question to Banwatch waits on its own.
BANWATCH = "standing_banwatch"
SHOWN_DAYS = 90  # the cases that the breakdown counts
# Whom bans elsewhere never lower. Fixed, so that no setting makes other servers' bans weigh more.
SAFE_DAYS, SAFE_CLEAN_DAYS = 180, 90


class Objected(Exception) :
	"""This member objected to member standing, so it isn't worked out for them."""


class Level(IntEnum) :
	"""How a member is doing, from best to worst."""
	PILLAR = 1
	OUTSTANDING = 2
	GOOD = 3
	NEUTRAL = 4
	WATCH = 5
	CONCERN = 6
	REPEAT = 7


LABELS = {
	Level.PILLAR      : "Pillar of the community",
	Level.OUTSTANDING : "Outstanding",
	Level.GOOD        : "Good standing",
	Level.NEUTRAL     : "Neutral",
	Level.WATCH       : "Watch",
	Level.CONCERN     : "Concern",
	Level.REPEAT      : "Repeat offender",
}


@dataclass(frozen=True)
class Threshold :
	"""A number that a server can change: its key, default and limits, and what it is."""
	key: ConfigMapping
	default: int
	lowest: int
	highest: int
	about: str


def _days(key: ConfigMapping, default: int, about: str) -> Threshold :
	return Threshold(key, default, 1, 3650, about)


THRESHOLDS: dict[str, Threshold] = {
	"pillar_days"        : _days(ConfigMapping.STANDING_PILLAR_DAYS, 365, "Pillar: days in the server"),
	"pillar_clean"       : _days(ConfigMapping.STANDING_PILLAR_CLEAN_DAYS, 365, "Pillar: days without a case"),
	"pillar_credits"     : Threshold(ConfigMapping.STANDING_PILLAR_CREDITS, 25, 0, 10000, "Pillar: solved-answer credits"),
	"outstanding_days"   : _days(ConfigMapping.STANDING_OUTSTANDING_DAYS, 180, "Outstanding: days in the server"),
	"outstanding_clean"  : _days(ConfigMapping.STANDING_OUTSTANDING_CLEAN_DAYS, 180, "Outstanding: days without a case"),
	"good_days"          : _days(ConfigMapping.STANDING_GOOD_DAYS, 30, "Good standing: days in the server"),
	"good_clean"         : _days(ConfigMapping.STANDING_GOOD_CLEAN_DAYS, 90, "Good standing: days without a case"),
	"watch_points"       : Threshold(ConfigMapping.STANDING_WATCH_POINTS, 1, 1, 1000, "Watch: infraction points"),
	"watch_days"         : _days(ConfigMapping.STANDING_WATCH_DAYS, 30, "Watch: days a warning counts"),
	"concern_days"       : _days(ConfigMapping.STANDING_CONCERN_DAYS, 90, "Concern: days a timeout or kick counts"),
	"repeat_escalations" : Threshold(ConfigMapping.STANDING_REPEAT_ESCALATIONS, 3, 1, 100,
	                                 "Repeat offender: automatic punishments from escalation"),
	"repeat_days"        : _days(ConfigMapping.STANDING_REPEAT_DAYS, 90, "Repeat offender: days those count"),
}


def available(guild_id: int) -> bool :
	"""Whether standing exists on this server: the review is approved, and the Moderation module is on."""
	return not Pending.is_pending(FEATURE) and Modules.is_enabled(guild_id, Modules.MODERATION)


def thresholds(guild_id: int) -> dict[str, int] :
	stored = ConfigData().get_guild(guild_id)
	found = {}
	for name, threshold in THRESHOLDS.items() :
		# Read as stored: get_key() turns 0 and 1 into False and True.
		value = str(stored.get(threshold.key, "")).strip()
		number = int(value) if value.isdecimal() and len(value) < 10 else -1
		found[name] = number if threshold.lowest <= number <= threshold.highest else threshold.default
	return found


def banwatch_on(guild_id: int) -> bool :
	return ConfigData().get_toggle(guild_id, ConfigMapping.STANDING_BANWATCH)


@dataclass(frozen=True)
class Standing :
	"""A member's level at one moment, why, and every signal behind it."""
	level: Level
	why: str
	signals: Signals.Signals
	bans: int | None = None  # None: not asked, or no answer
	bans_effect: str = ""

	@property
	def title(self) -> str :
		return f"{LABELS[self.level]} (level {int(self.level)} of {len(Level)})"

	def breakdown(self) -> list[tuple[str, str]] :
		"""Every signal, as a name and a value, starting with the rule that decided."""
		signals, recent = self.signals, self.signals.cases_in(SHOWN_DAYS)
		here = f"{signals.days_here} days" if signals.days_here is not None \
			else "not in this server" if signals.here is False else "unknown"
		lines = [
			("Why", self.why),
			("Account age", f"{signals.account_days} days"),
			("Time in this server", here),
			(f"Infraction points (last {Escalation.EXPIRES.days} days)", str(signals.points)),
			(f"Cases (last {SHOWN_DAYS} days)", _count(recent)),
		]
		if signals.cases and not recent :
			lines.append(("Last case", f"{(signals.now - signals.cases[0].at).days} days ago"))
		lines += [(f"Automod hits (last {Signals.HIT_DAYS} days)", str(signals.hits)),
		          ("Solved-answer credits", str(signals.credits))]
		if self.bans is not None :
			lines.append(("Bans known to Banwatch", f"{self.bans}{f' ({self.bans_effect})' if self.bans_effect else ''}"))
		return lines


def _count(cases: list[Signals.CaseFact]) -> str :
	if not cases :
		return "none"
	kinds = [f"{kind.value} {number}" for kind in CaseType if (number := sum(case.kind == kind for case in cases))]
	escalated = sum(case.escalated for case in cases)
	return f"{len(cases)} ({', '.join(kinds)}{f'; {escalated} from escalation' if escalated else ''})"


# == Choosing the level ==

def _bad_level(signals: Signals.Signals, limits: dict[str, int]) -> tuple[Level, str] | None :
	escalations = sum(case.escalated for case in signals.cases_in(limits["repeat_days"]))
	if escalations >= limits["repeat_escalations"] :
		return Level.REPEAT, f"escalation stepped in {escalations} times in the last {limits['repeat_days']} days"
	if signals.kick_step is not None and signals.points >= signals.kick_step :
		return Level.REPEAT, f"{signals.points} points, and escalation kicks at {signals.kick_step}"
	if signals.first_step is not None and signals.points >= signals.first_step :
		return Level.CONCERN, f"{signals.points} points, and escalation starts at {signals.first_step}"
	if any(case.kind in (CaseType.TIMEOUT, CaseType.KICK) for case in signals.cases_in(limits["concern_days"])) :
		return Level.CONCERN, f"a timeout or kick in the last {limits['concern_days']} days"
	if signals.points >= limits["watch_points"] :
		return Level.WATCH, f"{signals.points} infraction points"
	if any(case.kind == CaseType.WARN for case in signals.cases_in(limits["watch_days"])) :
		return Level.WATCH, f"a warning in the last {limits['watch_days']} days"
	return None


def _earned_level(signals: Signals.Signals, limits: dict[str, int]) -> tuple[Level, str] :
	if signals.days_here is None :
		return Level.NEUTRAL, "without a join date, time in this server can't count"
	if signals.days_here < limits["good_days"] :
		return Level.NEUTRAL, f"in this server for less than {limits['good_days']} days"
	level, why = Level.NEUTRAL, f"a case in the last {limits['good_clean']} days"
	for better, days, clean, credits in (
			(Level.GOOD, limits["good_days"], limits["good_clean"], 0),
			(Level.OUTSTANDING, limits["outstanding_days"], limits["outstanding_clean"], 0),
			(Level.PILLAR, limits["pillar_days"], limits["pillar_clean"], limits["pillar_credits"])) :
		if signals.days_here < days or signals.cases_in(clean) or signals.credits < credits :
			break
		level = better
		why = f"{days}+ days in this server and no cases in the last {clean} days" \
		      + (f", with {credits}+ solved-answer credits" if credits else "")
	return level, why


def decide(signals: Signals.Signals, limits: dict[str, int]) -> Standing :
	"""The level from this server's own signals."""
	level, why = _bad_level(signals, limits) or _earned_level(signals, limits)
	return Standing(level, why, signals)


def weigh(standing: Standing, bans: int | None) -> Standing :
	"""Adds the number of bans elsewhere. None (switched off, or no answer) changes nothing."""
	if bans is None :
		return standing
	level, signals = standing.level, standing.signals
	if bans <= 0 :
		effect = ""
	elif level >= Level.WATCH :
		effect = "this doesn't lower the level further"
	elif signals.days_here is not None and signals.days_here >= SAFE_DAYS and not signals.cases_in(SAFE_CLEAN_DAYS) :
		effect = f"this doesn't lower the level: {SAFE_DAYS}+ days here and no cases in the last {SAFE_CLEAN_DAYS} days"
	else :
		effect = f"this lowered the level by one step, from {LABELS[level]}"
		level = Level(level + 1)
	return replace(standing, level=level, bans=bans, bans_effect=effect)


# == For one member ==

async def bans_of(guild_id: int, user_id: int) -> int | None :
	"""How many bans Banwatch knows, if this server switched that on. None if not, or if Banwatch doesn't answer."""
	if Pending.is_pending(BANWATCH) or not available(guild_id) or not banwatch_on(guild_id) :
		return None
	return await BanWatch().fetchBanCount(user_id)


async def find(guild: discord.Guild, user_id: int) -> tuple[discord.Member | None, bool | None] :
	"""The member, and whether they are in the server; None if Discord doesn't say."""
	if (member := guild.get_member(user_id)) is not None :
		return member, True
	try :
		return await guild.fetch_member(user_id), True
	except discord.NotFound :
		return None, False
	except discord.HTTPException as e :
		logging.warning(f"Could not look up a member in {guild.id}: {type(e).__name__}")
		return None, None


def work_out(guild_id: int, user_id: int, member: discord.Member | None, here: bool | None, bans: int | None) -> Standing :
	"""Reads the signals and works out the standing. Ask available() first, or use standing_of()."""
	limits = thresholds(guild_id)
	days = max(SHOWN_DAYS, SAFE_CLEAN_DAYS, *(limits[name] for name in limits if name.endswith(("_clean", "_days"))))
	return weigh(decide(Signals.collect(guild_id, user_id, member, here, days), limits), bans)


async def standing_of(guild: discord.Guild, user_id: int) -> Standing | None :
	"""The member's standing now. None if standing doesn't exist on this server; raises Objected if it's off for them."""
	if not available(guild.id) :
		return None
	if StandingTransactions().is_off(user_id) :
		raise Objected()
	member, here = await find(guild, user_id)
	return work_out(guild.id, user_id, member, here, await bans_of(guild.id, user_id))
