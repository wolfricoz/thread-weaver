"""Who broke which automod rule (section 03, runbook item 03-4): server, member, rule, what was done, channel and time.
Never what they wrote.

Every hit is stored, whatever the action, so staff see patterns. Each server chooses how long: a year by default, 30
days to 2 years. A hit that led to a case is kept as long as the case, and is deleted with it.
"""
import logging
from datetime import datetime, timedelta, timezone

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.automod.rules import Forum, TYPES
from classes.kernel.ConfigData import ConfigData
from classes.moderation import Cases
from classes.support import RetentionPolicy
from data.enums.AutoMod import Action, DONE_LABELS
from database.database import AutomodInfractions
from database.transactions.AutoModInfractionTransactions import AutoModInfractionTransactions
from resources.configs.ConfigMapping import ConfigMapping

MIN_DAYS, DEFAULT_DAYS, MAX_DAYS = 30, 365, 730
# How many /history and /automod infractions list; the total is always shown.
MAX_SHOWN = 10
MAX_LISTED = 200


def rule_label(kind: str) -> str :
	return TYPES[kind].label if kind in TYPES else Forum.LABELS.get(kind, kind)


# == Storing ==

def record(guild_id: int, member_id: int, channel_id: int, hits: list[tuple[int | None, str, Action]],
           case_id: int | None = None) -> bool :
	"""Stores hits: rule ID (None for a forum's checks), rule type and what was done. The first is the one that led to
	the case, if there is one. Never raises: a message is handled whether or not this works."""
	try :
		AutoModInfractionTransactions().add([
			AutomodInfractions(server_id=guild_id, member_id=member_id, rule_id=rule_id, rule_type=kind, action=str(action),
			                   channel_id=channel_id, case_id=None if place else case_id)
			for place, (rule_id, kind, action) in enumerate(hits)])
		return True
	except SQLAlchemyError as e :
		logging.error(f"An automod infraction in {guild_id} could not be saved: {type(e).__name__}")
		return False


# == Reading ==

def count(guild_id: int, member_id: int, since: datetime | None = None) -> int :
	"""How many infractions a member has on a server, optionally only the ones after a moment."""
	return AutoModInfractionTransactions().count(guild_id, member_id, since)


def lines(guild: discord.Guild, user: discord.abc.User, most: int = MAX_SHOWN) -> list[str] :
	"""A member's latest infractions, newest first, and how many there are in all."""
	total = count(guild.id, user.id)
	if not total :
		return []
	recent = count(guild.id, user.id, datetime.now(timezone.utc) - timedelta(days=30))
	shown = [f"- {discord.utils.format_dt(row.created_at, 'd')} {rule_label(row.rule_type)} in <#{row.channel_id}>: "
	         f"{DONE_LABELS.get(row.action, row.action)}"
	         for row in AutoModInfractionTransactions().for_member(user.id, guild.id, most)]
	more = f"-# And {total - len(shown)} older." if total > len(shown) else ""
	return [f"**{total}** in all, **{recent}** in the last 30 days", *shown, *([more] if more else [])]


Cases.add_history_section("Automod", lines)


# == Keeping ==

def set_retention(guild_id: int, days: int) -> None :
	if not MIN_DAYS <= days <= MAX_DAYS :
		raise ValueError(f"{days} days is outside the limits")
	ConfigData().add_key(guild_id, ConfigMapping.AUTOMOD_RETENTION_DAYS, str(days), overwrite=True)


def retention_days(guild_id: int) -> int :
	days = ConfigData().get_key(guild_id, ConfigMapping.AUTOMOD_RETENTION_DAYS, DEFAULT_DAYS)
	return min(max(days, MIN_DAYS), MAX_DAYS) if isinstance(days, int) else DEFAULT_DAYS


def purge(most_days: int) -> int :
	"""Deletes what is older than each server's own period, which is never longer than most_days."""
	now, removed = datetime.now(timezone.utc), 0
	for server_id in AutoModInfractionTransactions().servers() :
		days = min(retention_days(server_id), most_days)
		removed += AutoModInfractionTransactions().purge(server_id, now - timedelta(days=days))
	return removed


RetentionPolicy.register("automod infractions", MAX_DAYS, purge)
