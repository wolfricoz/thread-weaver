"""Deletes messages in forum posts that match a regex, once they are old enough (/cleanup regex).

The forum task (ForumTaskActions.py) calls clean() for every open post. A post's opening message and pinned messages
always stay, as with /purge: without its opening message a post is broken, and `/cleanup missing_starter` would remove
it. The deleting itself is done by Purge.Job, which keeps to Discord's limits for old messages.
"""
import logging
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation.Purge import Filters, Job, Target, UNDELETABLE
from classes.support.regex import first_match

# How far back to look in a post, and how much to delete per run; the next run takes the rest. Deleting this many old
# messages takes about seven minutes, so it's normally done before the next run, an hour later.
SCAN = 1000
PER_RUN = 100


class CleanupJob(Job) :
	"""Deletes what one run found in one post, and logs it as a clean-up."""

	def __init__(self, thread: discord.Thread, targets: list[Target]) :
		super().__init__(thread, targets, Filters(), thread.guild.me, self._nobody, reason="Automated Cleanup: regex")

	@staticmethod
	async def _nobody(text: str) -> None :
		"""Nobody is waiting for an answer."""

	def start(self) -> None :
		Queue().add(self._next_bulk(), priority=0)

	async def _finish(self) -> None :
		if self.to_log :
			LogRouter.post(self.guild, LogCategory.MESSAGES, entries.messages_deleted(self.channel, [], self.to_log))
		if self.deleted :
			LogRouter.post(self.guild, LogCategory.MODERATION, entries.regex_cleanup(self.channel, self.deleted))


async def clean(thread: discord.Thread, patterns: list[str], days: int) -> int :
	"""Queues the deletion of messages that match one of the patterns and are older than `days`. Returns how many."""
	targets = []
	try :
		async for message in thread.history(limit=SCAN, before=datetime.now(timezone.utc) - timedelta(days=days),
		                                    oldest_first=False) :
			if message.id == thread.id or message.pinned or message.type in UNDELETABLE :
				continue
			if first_match(patterns, message.content) :
				targets.append(Target(message.id, message.author))
				if len(targets) >= PER_RUN :
					break
	except discord.HTTPException as e :
		logging.warning(f"Regex clean-up: post {thread.id} can't be read: {e.status}")
		return 0
	if targets :
		CleanupJob(thread, targets).start()
	return len(targets)
