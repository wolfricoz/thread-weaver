"""Setting up a forum: the checks and changes behind /forum and /cleanup, which api/forums.py uses too (item 11-3).

The functions raise Refused, whose text says why, before anything is written. Tag rules, forms, the Solved and Stale
tags, reply-time alerts and keep-alive have theirs next to the feature (TagRules, Templates, Solved, Nudge, Sla and
KeepAlive).
"""
import discord

from classes.automation.common import Refused
from classes.discordcontrollers.forum.AutoMod import AutoMod
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.support.regex import verify_regex_length, verify_regex_pattern
from data.enums.CleanUpTypes import CleanUpTypes
from data.enums.PatternTypes import ForumPatterns
from database.database import ForumPatterns as PatternRow, Forums
from database.transactions.ForumCleanupTransactions import ForumCleanupTransactions
from database.transactions.ForumTransactions import ForumTransactions
from resources.configs.ConfigMapping import ConfigMapping
from resources.configs.Limits import FREE_BLACKLIST_WORD_LIMIT, REGEX_MAX_LIMIT, REGEX_MIN_LIMIT

MAX_REMINDER = 1999
CLEANUP_OFF = "Your server does not have clean-up enabled! No changes have been made to the config."
# The clean-ups that need a number of days.
WITH_DAYS = (CleanUpTypes.OLD, CleanUpTypes.INACTIVITY, CleanUpTypes.REGEX)


# == Forums ==

def add(guild_id: int, forum: discord.ForumChannel) -> None :
	ForumTransactions().add(channel_id=forum.id, server_id=guild_id, name=forum.name)


def require(forum: discord.ForumChannel) -> Forums :
	"""The forum's settings. Refused while it isn't set up with the bot."""
	settings = ForumTransactions().get(forum.id)
	if settings is None :
		raise Refused(f"{forum.mention} isn't set up with the bot yet: use `/forum add` first.")
	return settings


def forget() -> None :
	"""After adding or removing forums: forum automod remembers which there are."""
	AutoMod().clear_cache()


# == Patterns and blocked words ==

def check_regex(pattern: str) -> None :
	if not verify_regex_length(pattern) :
		raise Refused(f"The provided pattern is too long ({REGEX_MAX_LIMIT}) or too short ({REGEX_MIN_LIMIT})")


def check_pattern(pattern: str) -> str :
	"""A regex for posts, the way it is stored."""
	check_regex(pattern)
	pattern = f"({pattern})"
	_check_valid(pattern)
	return pattern


def _check_valid(pattern: str) -> None :
	if not verify_regex_pattern(pattern) :
		raise Refused("The provided pattern is not a valid regex pattern. Please check your pattern and try again.")


def save_pattern(guild_id: int, forum: discord.ForumChannel, name: str, pattern: str,
                 action: str = ForumPatterns.block) -> PatternRow | None :
	"""Saves a pattern from check_pattern(), or a blocked word. Sets the forum up with the bot if it isn't yet."""
	if ForumTransactions().get(forum.id) is None :
		add(guild_id, forum)
	if ForumTransactions().count_patterns(forum.id) >= FREE_BLACKLIST_WORD_LIMIT and not AccessControl().is_premium(guild_id) :
		raise Refused(f"You have reached the limit of {FREE_BLACKLIST_WORD_LIMIT} blacklisted words for {forum.name}. "
		              f"Please remove some words or upgrade to premium to add more.")
	action = action.upper()
	# A regex stays as typed: in lower case \S would become \s. Matching ignores case anyway.
	if action == ForumPatterns.blacklist :
		pattern = pattern.lower()
	return ForumTransactions().add_pattern(channel_id=forum.id, name=name.lower(), action=action, pattern=pattern)


# == Clean-up ==

def cleanup_is_on(guild_id: int) -> bool :
	return ConfigData().get_toggle(guild_id, ConfigMapping.CLEANUP_ENABLED, "ENABLED", "ENABLED")


def check_cleanup(kind: CleanUpTypes, days: int | None = None, pattern: str | None = None) -> None :
	if kind == CleanUpTypes.REGEX :
		if not pattern :
			raise Refused("Please fill in `pattern`: the regex to look for.")
		check_regex(pattern)
		_check_valid(pattern)
	if kind in WITH_DAYS and (days is None or days < 1) :
		raise Refused("Please select a number of days to cleanup, you must choose more than 1 day.")


def save_cleanup(guild_id: int, forum: discord.ForumChannel, kind: CleanUpTypes, days: int | None = None,
                 pattern: str | None = None) -> None :
	"""Switches a clean-up on that check_cleanup() accepted. Sets the forum up with the bot if it isn't yet."""
	if ForumTransactions().get(forum.id) is None :
		add(guild_id, forum)
	ForumCleanupTransactions().add(forum.id, kind, days=days, extra=pattern)
