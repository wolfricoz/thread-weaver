"""The bot's error notices in the staff-only AUDIT channel: how they look, and deleting them after 90 days.

A notice names the server, the member and the command (modules/logs.py), with a reference to Sentry or, without Sentry, the
traceback as a file. Other notices of the bot are in the same channel, and people talk there. A message is only taken for
an error notice if this bot sent it and it has that reference on a line of its own, or a file with that name. Nothing else
the bot posts there has either: a server's name, which is in every notice, can't hold a line break.

The retention runner calls queue_purge() once a day. It reads the channel back from 90 days ago, one page per task in the
queue's low lane, and queues every deletion by itself: Discord can't delete messages older than 14 days in bulk, and the
queue waits a second before each. What a restart or the limits below leave behind is found again the next day.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel.EmbedReplies import text_of
from classes.kernel.Queue import Queue
from classes.support.devroom import audit_channel

RETENTION_DAYS = 90
FILE_NAME = "error.txt"
_REFERENCE = re.compile(r"^Sentry event: `\w+`$", re.MULTILINE)
# Per day: pages of 100 messages to read, and notices to delete.
PAGE = 100
MAX_PAGES = 200
MAX_DELETED = 200


def reference(event_id: str) -> str :
	"""The line that ties a notice to its Sentry event. is_error_notice() knows it by this."""
	return f"Sentry event: `{event_id}`"


def is_error_notice(message: discord.Message, bot_id: int) -> bool :
	return message.author.id == bot_id and (
			any(file.filename == FILE_NAME for file in message.attachments) or bool(_REFERENCE.search(text_of(message))))


def queue_purge(bot: discord.Client, days: int) -> int :
	"""Starts deleting notices that are over `days` old. Returns 0: they go later, and the tasks log how many."""
	Queue().add(_look(bot, datetime.now(timezone.utc) - timedelta(days=days), MAX_PAGES, MAX_DELETED), priority=0)
	return 0


async def _look(bot: discord.Client, before: datetime | discord.Object, pages: int, room: int) -> None :
	"""Reads one page, queues the deletion of the notices in it and then the next page."""
	place = await audit_channel(bot)
	if place is None :
		return
	try :
		page = [message async for message in place.history(limit=PAGE, before=before)]
	except discord.Forbidden :
		logging.warning("I can't delete old error notices: I need Read Message History in the AUDIT channel")
		return
	old = [message for message in page if is_error_notice(message, bot.user.id)][:room]
	for message in old :
		Queue().add(message.delete(), priority=0)
	if old :
		logging.info(f"Retention: deleting {len(old)} old error notices")
	if len(page) == PAGE and pages > 1 and room > len(old) :
		Queue().add(_look(bot, discord.Object(page[-1].id), pages - 1, room - len(old)), priority=0)
