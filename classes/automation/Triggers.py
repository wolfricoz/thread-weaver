"""The trigger matcher (section 06, runbook item 06-2): does this message contain, equal, start with or match X?

Autoresponders, automod's word filter and later the rule builder all use it. A Trigger is what to look for, plus the
channels and roles it's limited to (none means everywhere, everyone).

Saving. Building a Trigger is the check. BadPattern means it can't be saved, and its text is the reason to show:

	try :
		trigger = Trigger(match_type, pattern)
	except BadPattern as e :
		await send_response(interaction, str(e), ephemeral=True)
		return
	...  # store trigger.pattern, which has the surrounding spaces taken off

Matching. Build a server's triggers once and keep them until they change; building compiles the regex, so don't do it
per message. A stored pattern can be refused too, if the limits were lowered since: skip that one and log it.

	triggers = [Trigger(row.match_type, row.pattern, channels, roles, key=row.id) for row in rows]
	for trigger in matching(triggers, message) :
		...  # trigger.key says which row it was

- Upper and lower case are the same, for every match type.
- "Contains" also matches inside a longer word. For whole words, use a regex: `\\bword\\b`.
- A thread or forum post counts as its parent channel as well.
- A message without text (only a file or a sticker) never matches.
- Bots, staff and cooldowns are up to the feature.

Regex runs on re2, which can't be made to hang the way Python's `re` can. A small pattern can still compile into
something slow, so the compiled size is limited too (REGEX_MAX_PROGRAM_SIZE).
"""
from collections.abc import Iterable
from enum import StrEnum

import discord
import re2

from classes.support.regex import verify_regex_length
from resources.configs.Limits import REGEX_MAX_LIMIT, REGEX_MAX_PROGRAM_SIZE, REGEX_MIN_LIMIT


class MatchType(StrEnum) :
	"""How a trigger's pattern is compared with a message. The value is what gets stored."""
	CONTAINS = "contains"
	EXACT = "exact"
	STARTS_WITH = "starts_with"
	REGEX = "regex"


class BadPattern(ValueError) :
	"""A pattern that can't be used. The text says why, in words for the person who typed it."""


class Trigger :
	"""What to look for in a message, and where. Raises BadPattern if the pattern can't be used."""

	def __init__(self, match_type: MatchType | str, pattern: str, channels: Iterable[int] = (),
	             roles: Iterable[int] = (), key: object = None) :
		"""channels and roles are IDs; a message must be in one of the channels, and its author have one of the roles.
		key is for the feature itself, to know which of its triggers matched (a row ID, for example)."""
		self.match_type = MatchType(match_type)
		self.channels = frozenset(channels)
		self.roles = frozenset(roles)
		self.key = key
		if self.match_type is MatchType.REGEX :
			self.pattern = pattern
			self._regex = _compile(pattern)
		else :
			self.pattern = _check_text(pattern)
			self._text = self.pattern.casefold()

	def matches_text(self, text: str) -> bool :
		"""Looks at the text only, not at the channels and roles."""
		return self._found(text, text.casefold())

	def _found(self, text: str, folded: str) -> bool :
		match self.match_type :
			case MatchType.CONTAINS :
				return self._text in folded
			case MatchType.EXACT :
				return self._text == folded.strip()
			case MatchType.STARTS_WITH :
				return folded.lstrip().startswith(self._text)
			case _ :
				return self._regex.search(text) is not None

	def _applies(self, channels: set[int], roles: set[int]) -> bool :
		return (not self.channels or not self.channels.isdisjoint(channels)) and (
				not self.roles or not self.roles.isdisjoint(roles))


def matching(triggers: Iterable[Trigger], message: discord.Message) -> list[Trigger] :
	"""The triggers that go off for this message, in the order given."""
	text = message.content
	if not text or not triggers :
		return []
	# Worked out once per message, not once per trigger.
	folded = text.casefold()
	channels = {message.channel.id, getattr(message.channel, "parent_id", None)}
	roles = {role.id for role in getattr(message.author, "roles", ())}
	return [trigger for trigger in triggers if trigger._applies(channels, roles) and trigger._found(text, folded)]


def _check_text(pattern: str) -> str :
	pattern = pattern.strip()
	if not pattern :
		raise BadPattern("The text to look for can't be empty.")
	if len(pattern) > REGEX_MAX_LIMIT :
		raise BadPattern(f"The text to look for can be at most {REGEX_MAX_LIMIT} characters long; "
		                 f"this is {len(pattern)}.")
	return pattern


def _compile(pattern: str) :
	if not verify_regex_length(pattern) :
		raise BadPattern(f"A regex must be {REGEX_MIN_LIMIT} to {REGEX_MAX_LIMIT} characters long; "
		                 f"this is {len(pattern)}.")
	options = re2.Options()
	options.case_sensitive = False
	options.never_capture = True  # only whether it matches counts, and that's faster to answer
	options.log_errors = False
	try :
		regex = re2.compile(pattern, options=options)
	except re2.error as e :
		raise BadPattern(_reason(e)) from e
	except UnicodeError as e :
		raise BadPattern("That regex has a character in it that can't be used.") from e
	if regex.programsize > REGEX_MAX_PROGRAM_SIZE :
		raise BadPattern("That regex is too heavy to run on every message. Use fewer or smaller repeats, "
		                 "such as `{1,30}`.")
	return regex


def _reason(error: Exception) -> str :
	"""re2's own message, with help for what works in other regex flavours but not here."""
	detail = error.args[0] if error.args else ""
	detail = detail.decode(errors="replace") if isinstance(detail, bytes) else str(detail)
	shown = discord.utils.escape_mentions(detail).replace("`", "'")
	reason = f"That regex doesn't work: `{shown}`."
	if detail.startswith(("invalid perl operator", "invalid escape sequence")) :
		reason += " Look-arounds such as `(?=...)` and back-references such as `\\1` aren't supported."
	return reason
