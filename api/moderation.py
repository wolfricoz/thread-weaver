"""Automod rules, cases, escalation and staff groups for the dashboard (runbook item 11-3): what `/automod`, `/case
require_reason`, `/case message`, `/escalation` and `/staff group` set up.

Only settings. What members did (cases, infractions, points) has no route. Staff groups can only be changed by the
server owner; classes/kernel/StaffScopes.py checks that too, and logs every change to the moderation log.
"""
import json
from datetime import timedelta
from enum import StrEnum
from types import SimpleNamespace
from typing import Annotated

import discord
from pydantic import Field, StrictBool, StrictInt

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, log, not_found, readable, role_of, setup_router, \
	text_id, text_ids
from classes.automation.common import Refused
from classes.automod import Infractions, Rules
from classes.automod.rules import Field as RuleField, Number, TYPES
from classes.kernel import StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import AUTOMOD, MODERATION
from classes.kernel.StaffScopes import GROUPS, MANAGE_AUTOMOD, SCOPES
from classes.moderation import CaseSettings, Escalation, PunishmentDMs
from classes.moderation.Cases import BOT_PERMISSIONS, MAX_TIMEOUT, MIN_TIMEOUT
from data.enums.AutoMod import ACTION_LABELS, Action
from data.enums.Cases import CaseType
from database.database import AutomodRules
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from database.transactions.EscalationTransactions import EscalationTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.automod.RuleForm import MAX_LENGTH

router = setup_router()

WATCHED = (discord.TextChannel, discord.ForumChannel, discord.VoiceChannel, discord.StageChannel)
STAFF_PLACES = (discord.TextChannel, discord.ForumChannel, discord.CategoryChannel)
Seconds = Annotated[int, Field(ge=0, le=int(MAX_TIMEOUT.total_seconds()))]
Ids = Annotated[list[Id], Field(max_length=Rules.MAX_EXEMPT)]
GroupName = StrEnum("GroupName", {name.upper() : name for name in GROUPS})
StepAction = StrEnum("StepAction", {kind.name : kind.value for kind in BOT_PERMISSIONS})


class RuleChanges(Body) :
	"""What to change about a rule; anything left out stays."""
	# Per setting of the kind of rule: a number, or a list of lines. GET says which there are.
	settings: dict[str, StrictInt | list[str]] | None = None
	action: Action | None = None
	# Seconds, for a timeout.
	duration: Seconds | None = None
	# Who and where it skips; for a rule about chosen channels, channel_ids are the ones it is for.
	role_ids: Ids | None = None
	channel_ids: Ids | None = None
	enabled: StrictBool | None = None


class NewRule(RuleChanges) :
	"""A new automod rule."""
	kind: str


class Retention(Body) :
	"""How long automod remembers who broke a rule."""
	days: Annotated[int, Field(ge=Infractions.MIN_DAYS, le=Infractions.MAX_DAYS)]


class CaseMessage(Body) :
	"""The DM about one kind of case. An empty text brings the default back."""
	send: StrictBool | None = None
	text: Annotated[str, Field(max_length=PunishmentDMs.MAX_TEXT)] | None = None


class CaseChanges(Body) :
	"""What to change; anything left out stays."""
	require_reason: StrictBool | None = None
	points: dict[CaseType, Annotated[int, Field(ge=0, le=Escalation.MAX_POINTS)]] = {}
	messages: dict[CaseType, CaseMessage] = {}


class Step(Body) :
	"""What happens at a number of points. The duration is in seconds, for a timeout only."""
	action: StepAction
	duration: Seconds | None = None


class GroupRole(Body) :
	"""The role that gets a staff group."""
	role_id: Id


class GroupScope(Body) :
	"""Whether the group may do this."""
	allowed: StrictBool


class GroupChannel(Body) :
	"""A channel or category the group works in."""
	channel_id: Id


# == Automod ==

def field_data(field: RuleField) -> dict :
	limits = {"low" : field.low, "high" : field.high} if isinstance(field, Number) else {"most" : field.most}
	return {"key" : field.key, "label" : field.label, "help" : field.help, "list" : field.long, "default" : field.default} | limits


def rule_data(guild: discord.Guild, row: AutomodRules) -> dict :
	"""A rule, without the channels and roles that were deleted."""
	kind, stored = TYPES.get(row.rule_type), json.loads(row.settings)
	channels = stored.get("channels", ()) if kind and kind.for_channels else row.channel_ids
	return {
		"id"          : str(row.id),
		"kind"        : row.rule_type,
		"label"       : kind.label if kind else None,  # None: the bot doesn't have this kind any more
		"settings"    : {field.key : stored.get(field.key, field.default) for field in kind.fields} if kind else {},
		"action"      : row.action,
		"duration"    : row.duration,
		"role_ids"    : text_ids(i for i in row.role_ids if guild.get_role(i)),
		"channel_ids" : text_ids(i for i in channels if guild.get_channel(i)),
		"enabled"     : row.enabled,
		"problem"     : readable(guild, Rules.permission_problem(guild, row.action) or "") or None,
	}


def read_settings(kind: str, given: dict[str, int | list[str]]) -> dict :
	"""The settings as they are stored, read with the same functions as the form in Discord."""
	fields = {field.key : field for field in TYPES[kind].fields} if kind in TYPES else {}
	if unknown := sorted(set(given) - set(fields)) :
		raise Refused(f"This kind of rule has no setting called {unknown[0][:50]}.")
	found = {}
	for key, value in given.items() :
		if fields[key].long != isinstance(value, list) :
			raise Refused(f"{fields[key].label} must be a {'list' if fields[key].long else 'number'}.")
		typed = "\n".join(value) if isinstance(value, list) else str(value)
		if len(typed) > MAX_LENGTH :
			raise Refused(f"{fields[key].label} can have {MAX_LENGTH} characters in all.")
		found[key] = fields[key].read(typed)
	return found


def places(by: discord.Member, changes: RuleChanges) -> dict :
	"""The roles and channels that were sent, all of this server."""
	found = {}
	if changes.role_ids is not None :
		found["roles"] = [role_of(by.guild, i).id for i in changes.role_ids]
	if changes.channel_ids is not None :
		found["channels"] = [channel_of(by.guild, i, WATCHED).id for i in changes.channel_ids]
	return found


def require_rule(guildid: int, ruleid: int) -> AutomodRules :
	row = AutoModRuleTransactions().get(guildid, ruleid) if ruleid <= MAX_ID else None
	if row is None :
		raise not_found("Rule")
	return row


@router.get("/automod/{guildid}")
async def list_rules(guildid: int, by: discord.Member = asks(AUTOMOD, scope=MANAGE_AUTOMOD)) :
	"""The rules, the kinds of rule with their settings, and the limits."""
	return {
		"rules"          : [rule_data(by.guild, row) for row in AutoModRuleTransactions().for_server(guildid)],
		"kinds"          : [{"kind"         : kind, "label" : rule.label, "help" : rule.help, "action" : rule.action,
		                     "for_channels" : rule.for_channels, "warning" : rule.warning(),
		                     "fields"       : [field_data(field) for field in rule.fields]} for kind, rule in TYPES.items()],
		"actions"        : ACTION_LABELS,
		"retention_days" : Infractions.retention_days(guildid),
		"limits"         : {"rules"       : Rules.MAX_RULES, "regexes" : Rules.MAX_REGEXES, "exempt" : Rules.MAX_EXEMPT,
		                    "timeout_min" : int(MIN_TIMEOUT.total_seconds()), "timeout_max" : int(MAX_TIMEOUT.total_seconds()),
		                    "retention"   : [Infractions.MIN_DAYS, Infractions.MAX_DAYS]},
	}


@router.post("/automod/{guildid}/rules", status_code=201)
async def add_rule(guildid: int, new: NewRule, by: discord.Member = asks(AUTOMOD, scope=MANAGE_AUTOMOD)) :
	"""Makes a rule. Without an action it gets what suits its kind."""
	length = None if new.duration is None else timedelta(seconds=new.duration)
	Rules.check_duration(new.kind, new.action, length)
	found, settings = places(by, new), read_settings(new.kind, new.settings or {})
	row = Rules.add(guildid, new.kind, settings, new.action, length)
	if found or new.enabled is False :
		row = Rules.change(guildid, row.id, **found, enabled=new.enabled)
	log(by, f"automod rule {Rules.title(row)}", "added")
	return rule_data(by.guild, row)


@router.put("/automod/{guildid}/rules/{ruleid}")
async def change_rule(guildid: int, ruleid: int, changes: RuleChanges,
                      by: discord.Member = asks(AUTOMOD, scope=MANAGE_AUTOMOD)) :
	"""Changes a rule. Settings that aren't sent stay as they are."""
	row = require_rule(guildid, ruleid)
	found = places(by, changes)
	if changes.settings is not None :
		found["settings"] = read_settings(row.rule_type, changes.settings)
	row = Rules.change(guildid, ruleid, **found, action=changes.action, enabled=changes.enabled,
	                   duration=None if changes.duration is None else timedelta(seconds=changes.duration))
	log(by, f"automod rule {Rules.title(row)}", "changed")
	return rule_data(by.guild, row)


@router.delete("/automod/{guildid}/rules/{ruleid}")
async def remove_rule(guildid: int, ruleid: int, by: discord.Member = asks(AUTOMOD, scope=MANAGE_AUTOMOD)) :
	"""Removes a rule for good."""
	row = require_rule(guildid, ruleid)
	Rules.remove(guildid, ruleid)
	log(by, f"automod rule {Rules.title(row)}", None)
	return {"message" : f"Rule {Rules.title(row)} removed"}


@router.put("/automod/{guildid}/retention")
async def set_retention(guildid: int, retention: Retention, by: discord.Member = asks(AUTOMOD, scope=MANAGE_AUTOMOD)) :
	"""Sets after how many days automod forgets who broke a rule."""
	Infractions.set_retention(guildid, retention.days)
	log(by, ConfigMapping.AUTOMOD_RETENTION_DAYS, str(retention.days))
	return {"retention_days" : retention.days}


# == Cases and escalation ==

def case_settings(guild: discord.Guild) -> dict :
	return {
		"require_reason" : ConfigData().get_toggle(guild.id, ConfigMapping.CASE_REASON_REQUIRED),
		"points"         : Escalation.points_per_type(guild.id),
		"points_days"    : Escalation.EXPIRES.days,
		"messages"       : {kind : {"send"    : PunishmentDMs.is_on(guild.id, kind), "text" : PunishmentDMs.template(guild.id, kind),
		                            "default" : PunishmentDMs.DEFAULT_TEXTS[kind]} for kind in PunishmentDMs.SWITCHES},
		"steps"          : [{"points" : step.points, "action" : step.action, "duration" : step.duration}
		                    for step in EscalationTransactions().for_server(guild.id)],
		"limits"         : {"steps" : Escalation.MAX_STEPS, "points" : CaseSettings.MAX_TOTAL, "text" : PunishmentDMs.MAX_TEXT,
		                    "points_per_case" : Escalation.MAX_POINTS},
	}


@router.get("/moderation/{guildid}")
async def get_case_settings(guildid: int, by: discord.Member = asks(MODERATION, scope="cases.settings")) :
	"""The settings for cases, and the escalation steps. No cases."""
	return case_settings(by.guild)


@router.put("/moderation/{guildid}")
async def change_case_settings(guildid: int, changes: CaseChanges,
                               by: discord.Member = asks(MODERATION, scope="cases.settings")) :
	"""Changes whether a reason is needed, what cases are worth, and the DMs about them."""
	if wrong := (set(changes.points) | set(changes.messages)) - set(Escalation.POINT_KEYS) :
		raise Refused(f"A {sorted(wrong)[0]} has no points and no message.")
	if changes.require_reason is not None :
		CaseSettings.require_reason(by, changes.require_reason)
	for kind, points in changes.points.items() :
		CaseSettings.set_points(by, kind, points)
	for kind, message in changes.messages.items() :
		if message.send is not None :
			CaseSettings.switch_message(by, kind, message.send)
		if message.text is not None :
			CaseSettings.set_message(by, kind, message.text)
	return case_settings(by.guild)


def check_points(points: int) -> None :
	if not 1 <= points <= CaseSettings.MAX_TOTAL :
		raise Refused(f"A step can be at 1 to {CaseSettings.MAX_TOTAL} points.")


@router.put("/moderation/{guildid}/escalation/{points}")
async def set_step(guildid: int, points: int, step: Step,
                   by: discord.Member = asks(MODERATION, scope="cases.settings")) :
	"""Adds the step at this many points, or replaces it. `note` says what the bot still needs for it."""
	check_points(points)
	problem = CaseSettings.set_step(by, points, CaseType(step.action.value),
	                                None if step.duration is None else timedelta(seconds=step.duration))
	return case_settings(by.guild) | {"note" : readable(by.guild, problem or "")}


@router.delete("/moderation/{guildid}/escalation/{points}")
async def remove_step(guildid: int, points: int, by: discord.Member = asks(MODERATION, scope="cases.settings")) :
	"""Removes the step at this many points."""
	if not any(step.points == points for step in EscalationTransactions().for_server(guildid)) :
		raise not_found("Step")
	CaseSettings.remove_step(by, points)
	return case_settings(by.guild)


# == Staff groups ==

def staff_groups(guild: discord.Guild) -> dict :
	mapped = StaffScopes.groups(guild.id)
	found = {name : [group for group in mapped if group.name == name] for name in GROUPS}
	return {
		"groups"   : [{"name"        : name, "label" : GROUPS[name], "role_ids" : text_ids(group.role_id for group in roles),
		               "scopes"      : sorted(roles[0].scopes) if roles else [],
		               # None: it works in every channel.
		               "channel_ids" : text_ids(sorted(roles[0].channels)) if roles and roles[0].channels is not None else None}
		              for name, roles in found.items()],
		"scopes"   : [{"name" : scope.name, "label" : scope.label, "default_for" : list(scope.presets)}
		              for scope in SCOPES.values()],
		"owner_id" : text_id(guild.owner_id),
	}


def answer(by: discord.Member, text: str) -> dict :
	"""The groups as they are now. `message` says what was done, and warns about the first and last group."""
	return staff_groups(by.guild) | {"message" : readable(by.guild, text)}


@router.get("/staff/{guildid}")
async def list_staff_groups(guildid: int, by: discord.Member = asks(MODERATION, permission="manage_guild")) :
	"""The staff groups with their roles, scopes and channels, and every scope there is."""
	return staff_groups(by.guild)


@router.post("/staff/{guildid}/{group}/roles", status_code=201)
async def add_staff_role(guildid: int, group: GroupName, new: GroupRole, by: discord.Member = asks(MODERATION, owner=True)) :
	"""Gives a role this staff group. A role has one group, so this can move it."""
	return answer(by, StaffScopes.set_role(by, group.value, role_of(by.guild, new.role_id)))


@router.delete("/staff/{guildid}/roles/{roleid}")
async def remove_staff_role(guildid: int, roleid: int, by: discord.Member = asks(MODERATION, owner=True)) :
	"""Takes a role's staff group away, also when the role was deleted."""
	if all(group.role_id != roleid for group in StaffScopes.groups(guildid)) :
		raise not_found("Staff role")
	return answer(by, StaffScopes.remove_role(by, roleid))


@router.put("/staff/{guildid}/{group}/scopes/{scope}")
async def set_staff_scope(guildid: int, group: GroupName, scope: str, change: GroupScope,
                          by: discord.Member = asks(MODERATION, owner=True)) :
	"""Lets the group do something, or stops it from doing it."""
	return answer(by, (StaffScopes.allow if change.allowed else StaffScopes.deny)(by, group.value, scope))


@router.post("/staff/{guildid}/{group}/reset")
async def reset_staff_group(guildid: int, group: GroupName, by: discord.Member = asks(MODERATION, owner=True)) :
	"""Gives the group its default scopes back."""
	return answer(by, StaffScopes.reset(by, group.value))


@router.post("/staff/{guildid}/{group}/channels", status_code=201)
async def limit_staff_group(guildid: int, group: GroupName, new: GroupChannel,
                            by: discord.Member = asks(MODERATION, owner=True)) :
	"""Limits the group to this channel or category, next to the ones on its list."""
	return answer(by, StaffScopes.limit(by, group.value, channel_of(by.guild, new.channel_id, STAFF_PLACES)))


@router.delete("/staff/{guildid}/{group}/channels")
async def unlimit_staff_group(guildid: int, group: GroupName, by: discord.Member = asks(MODERATION, owner=True)) :
	"""Lets the group work in every channel again."""
	return answer(by, StaffScopes.unlimit(by, group.value))


@router.delete("/staff/{guildid}/{group}/channels/{channelid}")
async def remove_staff_channel(guildid: int, group: GroupName, channelid: int,
                               by: discord.Member = asks(MODERATION, owner=True)) :
	"""Takes a channel off the group's list, also when it was deleted."""
	if not any(channelid in (found.channels or ()) for found in StaffScopes.groups(guildid) if found.name == group.value) :
		raise not_found("Channel")
	channel = by.guild.get_channel(channelid) or SimpleNamespace(id=channelid, mention=f"<#{channelid}>")
	return answer(by, StaffScopes.unlimit(by, group.value, channel))
