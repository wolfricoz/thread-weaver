"""Fills in the placeholders in the messages a server can edit (section 06, runbook item 06-1).

Copied from AgeVerifier's classes/templating.py, so both bots take the same placeholders and treat them the same.

	context = {**member_context(member, guild), "ticket" : ticket.number}
	text = fit(render(template, context))
	await channel.send(text, allowed_mentions=member_mentions(member))

Every editable message goes through render(). Only `{name}` with a known name is replaced. Anything else in braces
stays as typed, so a stray `{` or a `{rules}` a server wrote never breaks the message, and nothing reaches into
Python objects the way str.format would. The template is read once: a value that itself contains `{server}`, such as
a member's name, is put in as it is and not filled in again.

The shared names ({user}, {server}, ...) come from classes/automation/context.py, which also explains how to add a
feature's own and how to keep a message from pinging.
"""
import re
from collections.abc import Callable, Mapping

from resources.configs.Limits import DISCORD_MESSAGE_LIMIT

PLACEHOLDER = re.compile(r"\{(\w+)\}")


def render(template: str | None, context: Mapping[str, object | Callable[[], object]]) -> str :
	"""Replaces each known {placeholder}. A value can be a function, called only when the template uses it (and then
	once), so a lookup such as a count only runs for messages that ask for it."""
	cache: dict[str, str] = {}

	def replace(match: re.Match) -> str :
		name = match.group(1)
		if name not in context :
			return match.group(0)
		if name not in cache :
			value = context[name]
			cache[name] = str(value() if callable(value) else value)
		return cache[name]

	return PLACEHOLDER.sub(replace, template or "")


def fit(text: str, room: int = DISCORD_MESSAGE_LIMIT) -> str :
	"""Trims text to room characters, ending in an ellipsis, so a message never has to be split. A split message
	repeats its buttons on every part."""
	if room <= 0 :
		return ""
	if len(text) <= room :
		return text
	return text[:room - 1] + "…"
