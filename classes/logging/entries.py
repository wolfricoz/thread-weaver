"""What one log entry looks like. LogRouter combines, routes and sends them (classes/logging/LogRouter.py).

LogEntry is the shape; below it is one function per event that builds its text, so every place that logs the
same event looks the same. Add yours here instead of writing the text where the event happens.

An entry is plain text, one to a few lines. Nobody is ever pinged by it, so mentions (<@id>, <#id>) are fine.
Text written by members goes through discord.utils.escape_markdown() first.
"""
from dataclasses import dataclass

import discord

from resources.configs.ConfigMapping import channels, log_channels, roles

MAX_VALUE = 300


@dataclass(frozen=True)
class LogEntry :
	"""One line or block in a log channel, plus what the ignore lists look at."""
	text: str
	# Where it happened (channel, thread or category) and whose event it is. The ignore lists check these; leave
	# them out for an entry that must be logged whoever did it, such as a setting change.
	channel: discord.abc.GuildChannel | discord.Thread | None = None
	member: discord.Member | discord.User | None = None
	# Name and content of a file to post with it.
	file: tuple[str, bytes] | None = None


def one_line(text) -> str :
	"""Text on one line and cut to a sensible length, so a value can't pose as another log entry."""
	text = " ".join(str(text).split())
	return text if len(text) <= MAX_VALUE else f"{text[:MAX_VALUE]}…"


def setting_change(changes: dict, user_name: str | None) -> LogEntry :
	"""Bot settings that changed: the new value per key, None for a key that was removed. No member is given, so
	the ignore lists never hide a setting change."""
	lines = [f"[CONFIG CHANGE] {one_line(user_name or 'Someone')} changed the configuration:"]
	for key, value in changes.items() :
		shown = "removed" if value is None or value == "" else one_line(value)
		if shown.isdecimal() :
			name = str(key).upper()
			shown = f"<#{shown}>" if name in channels + log_channels else f"<@&{shown}>" if name in roles else shown
		lines.append(f"- `{key}`: {shown}")
	return LogEntry("\n".join([*lines, "-# Turn this log off with `/config toggles`, key `LOG_CONFIG_CHANGES`."]))


def permission_template(user_id: int, action: str, name: str) -> LogEntry :
	"""A permission template that was created, changed or deleted (/permissions template)."""
	shown = discord.utils.escape_markdown(one_line(name))
	return LogEntry(f"🔐 <@{user_id}> {action} the permission template **{shown}**.")
