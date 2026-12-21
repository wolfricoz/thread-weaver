"""What one log entry looks like. LogRouter combines, routes and sends them (classes/logging/LogRouter.py).

LogEntry is the shape; below it is one function per event that builds its text, so every place that logs the
same event looks the same. Add yours here instead of writing the text where the event happens.

An entry is plain text, one to a few lines. Nobody is ever pinged by it, so mentions (<@id>, <#id>) are fine.
Text written by members goes through discord.utils.escape_markdown() first.
"""
from dataclasses import dataclass

import discord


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
