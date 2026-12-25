"""Changing the settings for cases and escalation: the one write path, for modules/Moderation.py and api/moderation.py.

Each function takes the member who asks (`by`), raises CaseRefused with the reason, saves and logs the change. Whether
that member may do it (the staff permission `cases.settings`) is for the caller to ask.
"""
from datetime import timedelta

import discord

from classes.automation.common import log_changes_by
from classes.kernel.ConfigData import ConfigData
from classes.moderation import PunishmentDMs
from classes.moderation.Cases import BOT_PERMISSIONS, CaseRefused, MAX_TIMEOUT, MIN_TIMEOUT
from classes.moderation.Escalation import MAX_POINTS, MAX_STEPS, POINT_KEYS
from classes.support import Durations
from classes.support.PermissionNotice import humanize_permission
from data.enums.Cases import CaseType
from database.transactions.EscalationTransactions import EscalationTransactions
from resources.configs.ConfigMapping import ConfigMapping

MAX_TOTAL = 1000  # the most points a step can be at


def _set(by: discord.Member, key: str, value: str | None) -> None :
	"""Saves a setting, or removes it for None, and logs the change."""
	if value is None :
		ConfigData().remove_key(by.guild.id, key)
	else :
		ConfigData().add_key(by.guild.id, key, value, overwrite=True)
	log_changes_by(by.guild, by, {key : value})


def _switch(on: bool) -> str :
	return "ENABLED" if on else "DISABLED"


# == Cases ==

def require_reason(by: discord.Member, required: bool) -> None :
	_set(by, ConfigMapping.CASE_REASON_REQUIRED, _switch(required))


def switch_message(by: discord.Member, kind: CaseType, on: bool) -> None :
	"""Whether members get a DM about this kind of case."""
	_set(by, PunishmentDMs.SWITCHES[kind], _switch(on))


def set_message(by: discord.Member, kind: CaseType, text: str) -> None :
	"""The text of that DM; empty for the default one."""
	if len(text) > PunishmentDMs.MAX_TEXT :
		raise CaseRefused(f"The text can be at most {PunishmentDMs.MAX_TEXT} characters; this is {len(text)}.")
	if text == PunishmentDMs.DEFAULT_TEXTS[kind] :
		text = ""
	_set(by, PunishmentDMs.TEXTS[kind], text or None)


def set_points(by: discord.Member, kind: CaseType, points: int) -> None :
	if not 0 <= points <= MAX_POINTS :
		raise CaseRefused(f"A case can be worth 0 to {MAX_POINTS} points.")
	_set(by, POINT_KEYS[kind], str(points))


# == Escalation ==

def step_text(duration: timedelta | int | None) -> str :
	return f"timeout of {Durations.describe(duration)}" if duration else "kick"


def set_step(by: discord.Member, points: int, action: CaseType, length: timedelta | None) -> str | None :
	"""Adds a step, or replaces the one at these points. Returns what the bot still needs for it, or None."""
	if (action == CaseType.TIMEOUT) != (length is not None) :
		raise CaseRefused("A timeout needs a `duration`, and a kick can't have one.")
	if length is not None and not MIN_TIMEOUT <= length <= MAX_TIMEOUT :
		raise CaseRefused("Pick a duration between 1 minute and 28 days, such as `30m`, `12h` or `7d`.")
	steps, guild = EscalationTransactions(), by.guild
	if len([step for step in steps.for_server(guild.id) if step.points != points]) >= MAX_STEPS :
		raise CaseRefused(f"A server can have {MAX_STEPS} steps. Remove one first.")
	steps.set(guild.id, points, action.value, int(length.total_seconds()) if length else None)
	log_changes_by(guild, by, {f"Escalation at {points} points" : step_text(length)})
	needed = BOT_PERMISSIONS[action]
	return None if getattr(guild.me.guild_permissions, needed) else \
		f"I need the **{humanize_permission(needed)}** permission for that."


def remove_step(by: discord.Member, points: int) -> None :
	if not EscalationTransactions().remove(by.guild.id, points) :
		raise CaseRefused(f"There is no step at {points} points.")
	log_changes_by(by.guild, by, {f"Escalation at {points} points" : None})
