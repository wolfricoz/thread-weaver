"""Deleting many messages at once with /purge (section 03, runbook item 03-11).

find() looks through a channel from the newest message back, and stops at the number asked for or after SCAN messages.
Nothing is deleted yet: the staff member sees how many match, with examples, and confirms. Job then deletes exactly
those messages, whatever was posted since:

- Newer than 14 days: in bulk, 100 at a time. Discord doesn't allow that for older ones.
- Older: one by one in the queue's low lane, with a pause between them. Discord only allows about 30 of those per two
  minutes; without the pause, waiting for that would hold up the whole queue. They're in memory only, so after a restart
  the rest isn't deleted.

Never deleted: pinned messages (looked up again on confirm), the first message of a forum post, and the few of Discord's
own messages that can't be deleted.

Only IDs and authors are kept between the preview and the end, never what the messages said. Deleting one by one would
fill the message log, so listeners/MessageLogs.py leaves those out (is_purged) and they get one entry together.
"""
import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import discord

from classes.automation.Triggers import Trigger
from classes.kernel import StaffScopes
from classes.kernel.EmbedReplies import split
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter

MAX_MESSAGES = 1000
SCAN = 5000
BULK = 100
# An hour less than Discord's 14 days, for the time between the preview and the deletion.
BULK_AGE = timedelta(days=14) - timedelta(hours=1)
TOO_OLD = 50034  # Discord's error code for a bulk delete with an older message in it
PACE = 4  # seconds between two old messages
EXAMPLES, EXAMPLE_LENGTH = 5, 80

PERMISSIONS = ["view_channel", "read_message_history", "manage_messages"]
LINK = re.compile(r"https?://\S", re.IGNORECASE)
KINDS = discord.MessageType
UNDELETABLE = {KINDS.recipient_add, KINDS.recipient_remove, KINDS.call, KINDS.channel_name_change,
               KINDS.channel_icon_change, KINDS.thread_starter_message}

# Messages that are being deleted one by one, for the message log.
_one_by_one: set[int] = set()


def is_purged(message_id: int) -> bool :
	"""Whether this deleted message is part of a purge that logs its messages together."""
	if message_id in _one_by_one :
		_one_by_one.discard(message_id)
		return True
	return False


@dataclass(frozen=True)
class Filters :
	"""What a message must have to be deleted. Everything that is set has to fit."""
	user_id: int | None = None
	bots: bool = False
	text: Trigger | None = None
	regex: Trigger | None = None
	attachments: bool = False
	links: bool = False
	embeds: bool = False
	after: datetime | None = None
	before: datetime | None = None

	def match(self, message: discord.Message) -> bool :
		content, embeds = split(message)
		return ((self.user_id is None or message.author.id == self.user_id)
		        and (not self.bots or message.author.bot)
		        and all(trigger is None or trigger.matches_text(content) for trigger in (self.text, self.regex))
		        and (not self.attachments or bool(message.attachments))
		        and (not self.links or LINK.search(content) is not None)
		        and (not self.embeds or bool(embeds)))

	def describe(self) -> str :
		"""For the moderation log. Not the text or regex itself: staff may have copied it from a message."""
		parts = [f"by <@{self.user_id}>" if self.user_id else None, "by bots" if self.bots else None,
		         "with a certain text" if self.text else None, "matching a regex" if self.regex else None,
		         "with files" if self.attachments else None, "with links" if self.links else None,
		         "with embeds" if self.embeds else None,
		         f"after {discord.utils.format_dt(self.after, 'f')}" if self.after else None,
		         f"before {discord.utils.format_dt(self.before, 'f')}" if self.before else None]
		return ", ".join(part for part in parts if part)


@dataclass(frozen=True)
class Target :
	"""One message to delete."""
	id: int
	author: discord.abc.User

	@property
	def is_old(self) -> bool :
		return datetime.now(timezone.utc) - discord.utils.snowflake_time(self.id) > BULK_AGE


@dataclass
class Found :
	"""The dry run: which messages, some examples, and whether the search stopped at SCAN messages."""
	targets: list[Target] = field(default_factory=list)
	examples: list[str] = field(default_factory=list)
	stopped_early: bool = False


async def refusal(member: discord.Member, channel) -> str | None :
	"""Why this member can't purge this channel, or None. They also have to be able to read it: the preview quotes it."""
	if not StaffScopes.has_scope(member, StaffScopes.PURGE_MESSAGES, channel) :
		return f"You can't delete messages in {channel.mention} with me."
	allowed = channel.permissions_for(member)
	unreadable = f"You can't read {channel.mention}, so you can't delete messages there."
	if not (allowed.view_channel and allowed.read_message_history) :
		return unreadable
	if isinstance(channel, discord.Thread) and channel.is_private() and not allowed.manage_threads :
		try :
			await channel.fetch_member(member.id)
		except discord.HTTPException :
			return unreadable
	return None


async def find(channel, filters: Filters, limit: int) -> Found :
	"""The newest messages that match, at most `limit`. Raises what Discord raises."""
	found, looked = Found(), 0
	async for message in channel.history(limit=SCAN, before=filters.before, after=filters.after, oldest_first=False) :
		looked += 1
		if message.pinned or message.type in UNDELETABLE or message.id == channel.id or not filters.match(message) :
			continue
		found.targets.append(Target(message.id, message.author))
		if len(found.examples) < EXAMPLES :
			found.examples.append(_example(message))
		if len(found.targets) >= limit :
			break
	found.stopped_early = looked >= SCAN and len(found.targets) < limit
	return found


def _example(message: discord.Message) -> str :
	text = " ".join(split(message)[0].split())
	text = f"{text[:EXAMPLE_LENGTH]}…" if len(text) > EXAMPLE_LENGTH else text or "(no text)"
	return (f"- {discord.utils.format_dt(message.created_at, 'R')} {message.author.mention}: "
	        f"{discord.utils.escape_mentions(discord.utils.escape_markdown(text))}")


async def without_pins(channel, targets: list[Target]) -> list[Target] :
	"""Leaves out what was pinned after the preview. Raises what Discord raises."""
	pinned = {message.id async for message in channel.pins(limit=None)}
	return [target for target in targets if target.id not in pinned]


class Job :
	"""One confirmed purge. start() queues it; `report` gets the texts for the staff member."""

	def __init__(self, channel, targets: list[Target], filters: Filters, by: discord.Member,
	             report: Callable[[str], Awaitable[None]], reason: str | None = None) :
		self.channel, self.guild, self.by, self.report = channel, channel.guild, by, report
		self.filters = filters
		self.reason = reason or f"/purge by {by}"
		new = [target for target in targets if not target.is_old]
		self.bulks = [new[i :i + BULK] for i in range(0, len(new), BULK)]
		self.old = [target for target in targets if target.is_old]
		self.deleted = 0
		self.problem: str | None = None
		# Of the ones deleted one by one: how many the message log would have shown.
		self.to_log = 0

	def start(self) -> None :
		Queue().add(self._next_bulk(), priority=2)

	async def _next_bulk(self) -> None :
		"""One bulk per task, so others get their turn in between."""
		if self.bulks and not self.problem :
			await self._delete_bulk(self.bulks.pop(0))
		if self.bulks and not self.problem :
			Queue().add(self._next_bulk(), priority=2)
		elif self.old and not self.problem :
			minutes = math.ceil(len(self.old) * PACE / 60)
			await self._say(f"Deleted {self.deleted} messages. {len(self.old)} are older than 14 days: Discord only lets me "
			                f"delete those one by one. That takes about {minutes} minute{'s' if minutes != 1 else ''}.")
			Queue().add(self._next_old(), priority=0)
		else :
			await self._finish()

	async def _delete_bulk(self, targets: list[Target]) -> None :
		try :
			await self.channel.delete_messages(targets, reason=self.reason)
			self.deleted += len(targets)
		except discord.NotFound :  # only for a single message, or when the channel is gone
			pass
		except discord.HTTPException as e :
			if e.code == TOO_OLD :
				self.old += targets
			else :
				self._stop(e)

	async def _next_old(self) -> None :
		target = self.old.pop(0)
		# As in the message log: not the bot's own, and nobody the server ignores.
		wanted = target.author.id != self.guild.me.id and LogRouter.wants(
			self.guild, LogCategory.MESSAGES, channel=self.channel, member=target.author)
		_one_by_one.add(target.id)
		try :
			await self.channel.get_partial_message(target.id).delete()
			self.deleted += 1
			self.to_log += wanted
		except discord.HTTPException as e :
			_one_by_one.discard(target.id)
			if not isinstance(e, discord.NotFound) :
				self._stop(e)
		if self.old and not self.problem :
			asyncio.get_running_loop().call_later(PACE, lambda : Queue().add(self._next_old(), priority=0))
		else :
			await self._finish()

	def _stop(self, error: discord.HTTPException) -> None :
		logging.warning(f"A purge in {self.guild.id} stopped: {error.status} {error.code}")
		self.problem = "I'm missing the Manage Messages permission there." if isinstance(error, discord.Forbidden) \
			else "Discord didn't let me go on. Try again later."

	async def _finish(self) -> None :
		if self.to_log :
			LogRouter.post(self.guild, LogCategory.MESSAGES, entries.messages_deleted(self.channel, [], self.to_log))
		if self.deleted :
			LogRouter.post(self.guild, LogCategory.MODERATION,
			               entries.purged(self.by, self.channel, self.deleted, self.filters.describe()))
		text = f"Deleted {self.deleted} message{'s' if self.deleted != 1 else ''} in {self.channel.mention}."
		await self._say(f"{text} ⚠️ I had to stop: {self.problem}" if self.problem else text)

	async def _say(self, text: str) -> None :
		try :
			await self.report(text)
		except discord.HTTPException as e :  # after 15 minutes Discord no longer takes an answer; the log has it
			logging.info(f"Could not report a purge in {self.guild.id}: {e.status}")
