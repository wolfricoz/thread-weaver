"""A server's automod rules: reading them for every message, and changing them (section 03, runbook item 03-4).

for_server() is kept in memory, so a message never asks the database. add(), change(), remove() and exempt_role() are
the one write path, for /automod and the dashboard; they raise Refused with the reason.

Any number of rules is free. MAX_RULES is only there so that one server can't slow the bot down for the others, and so
is MAX_REGEXES (classes/automod/rules/Words.py), which counts a server's regexes over all its rules.
"""
import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.automation.common import Refused
from classes.automod.rules import Rule, TYPES
from classes.moderation.Cases import MAX_TIMEOUT, MIN_TIMEOUT
from classes.support import Durations
from classes.support.PermissionNotice import humanize_permission
from data.enums.AutoMod import ACTION_LABELS, Action
from database.database import AutomodRules
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions

MAX_RULES = 100
MAX_REGEXES = 50
# How many roles or channels a rule can skip: as many as Discord's menus let you pick.
MAX_EXEMPT = 25
DEFAULT_TIMEOUT = timedelta(hours=1)
# Seconds before the rules are read again after the database failed.
RETRY = 60
NEEDS = {Action.TIMEOUT : "moderate_members", Action.KICK : "kick_members"}


@dataclass(frozen=True)
class Loaded :
	"""A rule that is on, ready to check messages with."""
	id: int
	rule: Rule
	action: Action
	duration: timedelta | None
	roles: frozenset[int]
	channels: frozenset[int]


_cache: dict[int, list[Loaded]] = {}
_failed: dict[int, float] = {}  # server ID: when the rules may be asked for again


# == Reading ==

def for_server(guild_id: int) -> list[Loaded] :
	"""The rules that are on. Read on every message, so kept in memory until a change."""
	if guild_id not in _cache :
		if _failed.get(guild_id, 0) > monotonic() :
			return []
		try :
			rows = AutoModRuleTransactions().for_server(guild_id)
		except SQLAlchemyError as e :
			logging.error(f"The automod rules of {guild_id} can't be read: {type(e).__name__}")
			_failed[guild_id] = monotonic() + RETRY
			return []
		_failed.pop(guild_id, None)
		_cache[guild_id] = [loaded for row in rows if row.enabled and (loaded := _load(row))]
	return _cache[guild_id]


def _load(row: AutomodRules) -> Loaded | None :
	try :
		return Loaded(row.id, TYPES[row.rule_type](json.loads(row.settings)), Action(row.action),
		              timedelta(seconds=row.duration) if row.duration else None, frozenset(row.role_ids),
		              frozenset(row.channel_ids))
	except (KeyError, ValueError, TypeError) as e :  # a type that is gone, or a limit that was lowered (Refused)
		logging.warning(f"Automod rule {row.id} ({row.rule_type}) can't be used any more, skipping it: {type(e).__name__}")
		return None


def forget(guild_id: int) -> None :
	"""Reads the rules again at the next message. Their counters start over."""
	_cache.pop(guild_id, None)
	_failed.pop(guild_id, None)


# == Showing ==

def title(row: AutomodRules) -> str :
	kind = TYPES.get(row.rule_type)
	return f"#{row.id} {kind.label if kind else row.rule_type}"


def action_text(row: AutomodRules) -> str :
	length = f" for {Durations.describe(row.duration)}" if row.duration else ""
	return f"{ACTION_LABELS[Action(row.action)]}{length}"


def needed_for(action: str) -> list[str] :
	"""The permissions the bot needs on the server for this action."""
	if action == Action.LOG :
		return []
	return [name for name in ("manage_messages", NEEDS.get(Action(action))) if name]


def permission_problem(guild: discord.Guild, action: str) -> str | None :
	"""What the bot needs for this action and doesn't have."""
	missing = [name for name in needed_for(action) if not getattr(guild.me.guild_permissions, name)]
	if not missing :
		return None
	return f"I still need {' and '.join(f'**{humanize_permission(name)}**' for name in missing)} for this rule."


# == Changing ==

def read_settings(kind: str, typed: dict[str, str]) -> dict :
	"""The settings for what was typed in the form."""
	return {field.key : field.read(typed.get(field.key, "")) for field in _type(kind).fields}


def check_settings(guild_id: int, kind: str, settings: dict, rule_id: int | None = None) -> None :
	"""Raises Refused if a rule can't have these settings. rule_id: the rule they are for, if it's there already."""
	_check(kind, settings, [row for row in AutoModRuleTransactions().for_server(guild_id) if row.id != rule_id])


def check_duration(kind: str, action: str | None, duration: timedelta | None) -> None :
	"""Refuses a length for a new rule that doesn't time out. Without an action it's the type's own."""
	if duration is not None and (action or _type(kind).action) != Action.TIMEOUT :
		raise Refused("Only a timeout has a duration.")


def add(guild_id: int, kind: str, settings: dict | None = None, action: str | None = None,
        duration: timedelta | None = None) -> AutomodRules :
	"""Makes a rule. Without an action or duration it gets the type's own."""
	rule = _type(kind)
	settings = settings or {}
	if action is None :
		action, duration = rule.action, duration or rule.duration
	columns = _action(action, duration or (rule.duration if action == Action.TIMEOUT else None))
	rows = AutoModRuleTransactions().for_server(guild_id)
	if len(rows) >= MAX_RULES :
		raise Refused(f"A server can have {MAX_RULES} rules. Put more in one rule, or remove one you don't use.")
	_check(kind, settings, rows)
	try :
		return AutoModRuleTransactions().add(guild_id, rule_type=kind, settings=json.dumps(settings), **columns)
	finally :
		forget(guild_id)


def change(guild_id: int, rule_id: int, *, settings: dict | None = None, action: str | None = None,
           duration: timedelta | None = None, roles: list[int] | None = None, channels: list[int] | None = None,
           enabled: bool | None = None) -> AutomodRules :
	"""Changes what is given and returns the result. For a rule about chosen channels, `channels` are those; for every
	other rule they are the ones it skips. Settings that aren't given stay as they are."""
	rows = AutoModRuleTransactions().for_server(guild_id)
	row = next((row for row in rows if row.id == rule_id), None)
	if row is None :
		raise Refused("That rule was removed.")
	columns = {}
	if roles is not None :
		columns["exempt_roles"] = _ids(roles)
	if channels is not None :
		if _type(row.rule_type).for_channels :
			settings = (settings or {}) | {"channels" : sorted(channels[:MAX_EXEMPT])}
		else :
			columns["exempt_channels"] = _ids(channels)
	if settings is not None :
		settings = json.loads(row.settings) | settings
		_check(row.rule_type, settings, [other for other in rows if other.id != rule_id])
		columns["settings"] = json.dumps(settings)
	if action is not None or duration is not None :
		current = timedelta(seconds=row.duration) if row.duration else None
		columns |= _action(action or row.action, duration or current, given=duration)
	if enabled is not None :
		columns["enabled"] = enabled
	if not columns :
		return row
	try :
		changed = AutoModRuleTransactions().update(guild_id, rule_id, **columns)
	finally :
		forget(guild_id)
	if changed is None :
		raise Refused("That rule was removed.")
	return changed


def remove(guild_id: int, rule_id: int) -> bool :
	try :
		return AutoModRuleTransactions().remove(guild_id, rule_id)
	finally :
		forget(guild_id)


def exempt_role(guild_id: int, role_id: int, exempt: bool = True, rule_ids: list[int] | None = None) -> int :
	"""Lets a role past these rules, or past every rule the server has now; exempt=False takes that back. Returns how
	many rules changed. A rule that is made later doesn't know the role yet."""
	changed = 0
	for row in AutoModRuleTransactions().for_server(guild_id) :
		if (rule_ids is None or row.id in rule_ids) and (role_id in row.role_ids) != exempt :
			change(guild_id, row.id, roles=[*row.role_ids, role_id] if exempt
			       else [i for i in row.role_ids if i != role_id])
			changed += 1
	return changed


def _type(kind: str) -> type[Rule] :
	if kind not in TYPES :
		raise Refused("Pick a kind of rule from the list.")
	return TYPES[kind]


def _check(kind: str, settings: dict, others: list[AutomodRules]) -> None :
	"""Building the rule is the check; it raises Refused."""
	_type(kind)(settings)
	regexes = len(settings.get("regexes", ()))
	if not regexes :
		return
	total = regexes + sum(len(json.loads(row.settings).get("regexes", ())) for row in others)
	if total > MAX_REGEXES :
		raise Refused(f"All rules together can have {MAX_REGEXES} regexes; this would make {total}. "
		              f"Plain words have no such limit.")


def _action(action: str, duration: timedelta | None, given: timedelta | None = None) -> dict :
	if action not in set(Action) :
		raise Refused("Pick an action from the list.")
	if action != Action.TIMEOUT :
		if given is not None :
			raise Refused("Only a timeout has a duration.")
		return {"action" : str(action), "duration" : None}
	duration = duration or DEFAULT_TIMEOUT
	if not MIN_TIMEOUT <= duration <= MAX_TIMEOUT :
		raise Refused("A timeout lasts between 1 minute and 28 days.")
	return {"action" : str(action), "duration" : int(duration.total_seconds())}


def _ids(ids: list[int]) -> str :
	ids = sorted(set(ids))
	if len(ids) > MAX_EXEMPT :
		raise Refused(f"A rule can skip at most {MAX_EXEMPT} roles and {MAX_EXEMPT} channels.")
	return ",".join(str(i) for i in ids)
