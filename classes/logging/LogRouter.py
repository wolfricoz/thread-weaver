"""Where every server log entry goes. Features never send to a log channel themselves; they call

	LogRouter.post(guild, LogCategory.MODERATION, LogEntry("**Kick** <@1> by <@2>", member=target))

post() is a normal function (no await). It returns at once and never raises, so logging can't break the feature
that logs. True means the entry will be sent; False means the server doesn't want it (or can't have it). Build
the entry with a function in classes/logging/entries.py.

What happens to an entry:
1. The Logging module must be on. `carry_over=True` is only for the two logs that are older than the module,
   setting changes and automod hits: on a server that never touched the module switch they keep going to the
   channel set for them (CHANGES_LOG, AUTOMOD_LOG). A server that switched Logging off gets nothing.
   Don't use it for anything new, or servers get logs they never asked for.
2. The ignore lists (channels, roles, users, bots) are checked against entry.channel and entry.member.
3. The category's channel is used, or else the default channel (LOG_CHANNEL). Neither set: not logged.
4. Every entry is an embed, coloured by its category. Entries for the same channel within COMBINE_SECONDS become one
   message, sent through the queue's low lane. When more are waiting than fit as separate embeds (MAX_EMBEDS), entries
   of the same category share one. An embed shows when its entry was logged, which is kept from the moment of post()
   however long the entry waits; in a shared embed every entry starts with its own date and time. Without
   the Embed Links permission the text is posted without embeds.
   A channel never has more than one task in the queue, however busy the server is. If more than MAX_PENDING
   entries are waiting, new ones are counted instead of kept, and the log says how many were left out.

A log channel that is gone or refuses the bot isn't asked again for BLOCK_SECONDS; the entries for it are dropped.
Missing permissions are reported to staff by PermissionNotice (at most once an hour). A deleted channel isn't
reported in another channel, since that could be a public one: `/logging channel` shows it.

Nothing is stored: waiting entries are in memory only, and the bot's own log never gets their text.
"""
import asyncio
import io
import logging
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging.entries import LogEntry
from classes.support.PermissionNotice import PermissionNotice
from resources.configs.ConfigMapping import ConfigMapping

COMBINE_SECONDS = 3
MAX_PENDING = 500
BLOCK_SECONDS = 3600
# Discord allows 2000 characters without an embed, and 10 embeds with together 6000 characters, 10 files and 10 MB per
# message; these leave some room. MAX_TEXT is for one embed too, so its text also fits a message without embeds.
MAX_TEXT = 1900
MAX_EMBEDS = 10
MAX_EMBEDS_TEXT = 5700
# Room for the date and time in front of an entry (_Block.stamped).
STAMP_ROOM = 40
MAX_FILES = 10
MAX_FILE_BYTES = 8_000_000


class LogCategory(StrEnum) :
	"""The kinds of log entry; each can have its own channel."""
	MESSAGES = "messages"
	MEMBERS = "members"
	MODERATION = "moderation"
	SERVER = "server"
	VOICE = "voice"
	BOT_SETTINGS = "bot settings"


# Moderation and bot settings use the keys servers had before the Logging module, so their setup keeps working.
CHANNEL_KEYS = {
	LogCategory.MESSAGES     : ConfigMapping.LOG_MESSAGES_CHANNEL,
	LogCategory.MEMBERS      : ConfigMapping.LOG_MEMBERS_CHANNEL,
	LogCategory.MODERATION   : ConfigMapping.AUTOMOD_LOG,
	LogCategory.SERVER       : ConfigMapping.LOG_SERVER_CHANNEL,
	LogCategory.VOICE        : ConfigMapping.LOG_VOICE_CHANNEL,
	LogCategory.BOT_SETTINGS : ConfigMapping.CHANGE_LOG_CHANNEL,
}


COLOURS = {
	LogCategory.MESSAGES     : discord.Colour.blurple(),
	LogCategory.MEMBERS      : discord.Colour.green(),
	LogCategory.MODERATION   : discord.Colour.red(),
	LogCategory.SERVER       : discord.Colour.gold(),
	LogCategory.VOICE        : discord.Colour.purple(),
	LogCategory.BOT_SETTINGS : discord.Colour.light_grey(),
}


@dataclass
class _Block :
	"""The text of one embed, or a piece of a long entry that is waiting to become one."""
	text: str
	category: LogCategory | None = None
	when: datetime | None = None  # when it was logged, not when it is sent
	file: tuple[str, bytes] | None = None
	view: object = None
	continues: bool = False  # the next piece of a long entry
	shared: bool = False  # holds several entries, each with its own date and time

	def stamped(self) -> str :
		"""The text after its own date and time, for an embed with several entries."""
		if self.when is None or self.continues :
			return self.text
		unix = int(self.when.timestamp())
		return f"<t:{unix}:d> <t:{unix}:T> {self.text}"

	def embed(self) -> discord.Embed :
		return discord.Embed(description=self.text, colour=COLOURS.get(self.category), timestamp=self.when)


def split_text(text: str) -> list[str] :
	"""Cuts a text into pieces that fit a message, between lines where possible."""
	pieces = []
	while len(text) > MAX_TEXT :
		cut = text.rfind("\n", 1, MAX_TEXT + 1)
		if cut == -1 :
			cut = MAX_TEXT
		pieces.append(text[:cut])
		text = text[cut :].removeprefix("\n")
	return [*pieces, text] if text or not pieces else pieces


class _Outbox :
	"""The entries waiting for one log channel."""

	def __init__(self, guild: discord.Guild, channel_id: int) :
		self.guild = guild
		self.channel_id = channel_id
		self.pieces: deque[_Block] = deque()
		self.left_out = 0
		self.timer: asyncio.TimerHandle | None = None
		self.task = None
		self.sending = False

	def add(self, entry: LogEntry, category: LogCategory) -> bool :
		if len(self.pieces) >= MAX_PENDING :
			self.left_out += 1
			return False
		text, file = entry.text, entry.file
		if file is not None and len(file[1]) > MAX_FILE_BYTES :
			text, file = f"{text}\n-# {file[0]} is too big to post here.", None
		pieces, now = split_text(text), discord.utils.utcnow()
		self.pieces.extend(_Block(piece, category, now, continues=n > 0) for n, piece in enumerate(pieces))
		self.pieces[-1].file, self.pieces[-1].view = file, entry.view
		return True

	def next_message(self) -> tuple[list[_Block], list[tuple[str, bytes]], object] | None :
		"""Takes as many waiting entries as fit in one message: a block of text per embed, the files and the view."""
		if not self.pieces and self.left_out :
			self.pieces.append(_Block(f"-# {self.left_out} more entries were left out: too many at once."))
			self.left_out = 0
		if not self.pieces :
			return None
		blocks, files, size = [], [], 0
		share = len(self.pieces) > MAX_EMBEDS
		while self.pieces :
			piece = self.pieces[0]
			if piece.view is not None :
				if blocks :
					break
				self.pieces.popleft()
				# A whole layout has no text of its own, and Discord doesn't take an embed next to it.
				return [piece] if piece.text else [], [piece.file] if piece.file else [], piece.view
			last = blocks[-1] if blocks else None
			joins = share and last is not None and last.category == piece.category \
				and len(last.text) + len(piece.text) + 2 * STAMP_ROOM <= MAX_TEXT
			length = len(piece.text) + (STAMP_ROOM if share else 1)
			file_size = sum(len(data) for _, data in files) + (len(piece.file[1]) if piece.file else 0)
			if blocks and ((not joins and len(blocks) == MAX_EMBEDS) or size + length > MAX_EMBEDS_TEXT
			               or (piece.file and (len(files) == MAX_FILES or file_size > MAX_FILE_BYTES))) :
				break
			self.pieces.popleft()
			size += length
			if joins :
				if not last.shared :
					last.text, last.shared = last.stamped(), True
				last.text = f"{last.text}\n{piece.stamped()}"
			else :
				blocks.append(replace(piece, file=None))
			if piece.file :
				files.append(piece.file)
		return blocks, files, None

	def clear(self) -> None :
		self.pieces.clear()
		self.left_out = 0


class LogRouter :
	"""Checks, routes, combines and sends log entries. Use LogRouter.post()."""

	_outboxes: dict[int, _Outbox] = {}
	# Log channels that are gone or refused the bot: channel id -> when to try again (monotonic).
	_blocked: dict[int, float] = {}

	@classmethod
	def post(cls, guild: discord.Guild | None, category: LogCategory, entry: LogEntry, *,
	         carry_over: bool = False, own_channel: str | None = None) -> bool :
		"""Logs an entry. Returns whether it will be sent. Never raises. See the top of this file.
		own_channel: a config key whose channel, if set, is used instead of the category's."""
		try :
			if guild is None :
				return False
			channel_id = cls._route(guild.id, category, carry_over, own_channel)
			if channel_id is None or cls._is_blocked(channel_id) or cls._is_ignored(guild.id, entry) :
				return False
			outbox = cls._outboxes.setdefault(channel_id, _Outbox(guild, channel_id))
			outbox.guild = guild
			added = outbox.add(entry, category)
			cls._wake(outbox)
			return added
		except Exception as e :
			logging.error(f"Could not log a {category} entry in {getattr(guild, 'id', '?')}: {e}", exc_info=True)
			return False

	@classmethod
	def wants(cls, guild: discord.Guild | None, category: LogCategory, *, channel=None, member=None) -> bool :
		"""Whether the server would log an entry like this. For callers that have work to do before they can build
		it, or that show several people's things in one entry. Never raises."""
		try :
			if guild is None :
				return False
			channel_id = cls._route(guild.id, category, False)
			return channel_id is not None and not cls._is_blocked(channel_id) \
				and not cls._is_ignored(guild.id, LogEntry("", channel=channel, member=member))
		except Exception as e :
			logging.error(f"Could not check the {category} log of {getattr(guild, 'id', '?')}: {type(e).__name__}")
			return False

	@classmethod
	def channel_for(cls, guild_id: int, category: LogCategory) -> int | None :
		"""The ID of the channel this category is posted in, or None if it isn't logged."""
		return cls._route(guild_id, category, False)

	@staticmethod
	def channel_id(guild_id: int, key: str) -> int | None :
		"""The channel ID stored under a log key, or None."""
		value = str(ConfigData().get_guild(guild_id).get(key, "")).strip()
		return int(value) if value.isdecimal() else None

	@classmethod
	def unblock(cls, channel_id: int) -> None :
		"""Tries a channel again at once, for when staff just picked it."""
		cls._blocked.pop(channel_id, None)

	@classmethod
	def reset(cls) -> None :
		"""Forgets everything that is waiting. For tests."""
		for outbox in cls._outboxes.values() :
			if outbox.timer is not None :
				outbox.timer.cancel()
		cls._outboxes.clear()
		cls._blocked.clear()

	# == Whether and where ==

	@classmethod
	def _route(cls, guild_id: int, category: LogCategory, carry_over: bool, own_channel: str | None = None) -> int | None :
		own = (cls.channel_id(guild_id, own_channel) if own_channel else None) \
			or cls.channel_id(guild_id, CHANNEL_KEYS[category])
		if Modules.is_enabled(guild_id, Modules.LOGGING) :
			return own or cls.channel_id(guild_id, ConfigMapping.LOG_CHANNEL)
		never_switched = not ConfigData().get_guild(guild_id).get(ConfigMapping.MODULE_LOGGING)
		return own if carry_over and never_switched else None

	@classmethod
	def _is_blocked(cls, channel_id: int) -> bool :
		until = cls._blocked.get(channel_id)
		if until is None :
			return False
		if time.monotonic() < until :
			return True
		del cls._blocked[channel_id]
		return False

	@staticmethod
	def _is_ignored(guild_id: int, entry: LogEntry) -> bool :
		def ignored(key: str) -> set[int] :
			return ConfigData().get_id_list(guild_id, key)

		if entry.channel is not None :
			ids = {entry.channel.id, getattr(entry.channel, "parent_id", None)}
			# A thread has no category of its own, and discord.py raises if its channel isn't cached.
			holder = entry.channel.parent if isinstance(entry.channel, discord.Thread) else entry.channel
			ids.add(getattr(holder, "category_id", None))
			if ids & ignored(ConfigMapping.LOG_IGNORED_CHANNELS) :
				return True
		if entry.member is None :
			return False
		if entry.member.id in ignored(ConfigMapping.LOG_IGNORED_USERS) | ignored(ConfigMapping.LOG_IGNORED_BOTS) :
			return True
		roles = {role.id for role in getattr(entry.member, "roles", ())}
		return bool(roles & ignored(ConfigMapping.LOG_IGNORED_ROLES))

	# == Sending ==

	@classmethod
	def _wake(cls, outbox: _Outbox) -> None :
		"""Starts the few seconds of waiting for more entries, unless this channel's message is already coming."""
		if outbox.timer is not None or outbox.sending or cls._is_queued(outbox) :
			return
		try :
			outbox.timer = asyncio.get_running_loop().call_later(COMBINE_SECONDS, cls._enqueue, outbox)
		except RuntimeError :  # not on the event loop
			cls._enqueue(outbox)

	@staticmethod
	def _is_queued(outbox: _Outbox) -> bool :
		# Looked up instead of remembered: /restart_queue can empty the queue.
		return outbox.task is not None and outbox.task in Queue().low_priority_queue

	@classmethod
	def _enqueue(cls, outbox: _Outbox) -> None :
		outbox.timer = None
		if not cls._is_queued(outbox) :
			outbox.task = cls._send_next(outbox)
			Queue().add(outbox.task, priority=0)

	@classmethod
	async def _send_next(cls, outbox: _Outbox) -> None :
		"""Sends one message for a channel, and queues the next one if there is more."""
		if outbox.sending :
			return
		outbox.sending = True
		try :
			message = outbox.next_message()
			if message is not None and not await cls._deliver(outbox, *message) :
				outbox.clear()
		except Exception as e :
			# Not the error's own text: it could quote the entry, and this is the bot's log file.
			logging.warning(f"A log message for channel {outbox.channel_id} in {outbox.guild.id} was lost: "
			                f"{type(e).__name__} {getattr(e, 'status', '')} {getattr(e, 'code', '')}".rstrip())
		finally :
			outbox.sending = False
			outbox.task = None
			if outbox.pieces or outbox.left_out :
				cls._enqueue(outbox)
			elif outbox.timer is None :
				cls._outboxes.pop(outbox.channel_id, None)

	@classmethod
	async def _deliver(cls, outbox: _Outbox, blocks: list[_Block], files: list[tuple[str, bytes]], view=None) -> bool :
		"""Sends one message. False if the channel can't be used, so what is waiting for it can go."""
		guild = outbox.guild
		channel = await cls._find_channel(guild, outbox.channel_id)
		if channel is None :
			return False
		send = "send_messages_in_threads" if isinstance(channel, discord.Thread) else "send_messages"
		missing = check_missing_channel_permissions(channel, [
			"view_channel", send, *(["embed_links"] if blocks else []), *(["attach_files"] if files else [])])
		if missing :
			await PermissionNotice.notify(guild, channel=channel, missing=missing, purpose="post log entries")
			if not {"embed_links", "attach_files"}.issuperset(missing) :
				return False
			if "attach_files" in missing :
				note, files = "-# I need the Attach Files permission to add the file.", []
				blocks = [*blocks[:-1], replace(blocks[-1], text=f"{blocks[-1].text}\n{note}")] if blocks else blocks
		options = {"allowed_mentions" : discord.AllowedMentions.none()}
		last = {}
		if files :
			last["files"] = [discord.File(io.BytesIO(data), name) for name, data in files]
		if view is not None :
			last["view"] = view
		try :
			if blocks and "embed_links" not in missing :
				await channel.send(embeds=[block.embed() for block in blocks], **options, **last)
			else :
				*first, text = split_text("\n".join(block.text for block in blocks))
				for part in first :
					await channel.send(part, suppress_embeds=True, **options)
				await channel.send(text or None, suppress_embeds=True, **options, **last)
		except (discord.Forbidden, discord.NotFound) as e :
			cls._block(guild, outbox.channel_id, e)
			return False
		return True

	@classmethod
	async def _find_channel(cls, guild: discord.Guild, channel_id: int) :
		"""Not ConfigData.get_channel(): that reports a missing channel in public, here for every message."""
		channel = guild.get_channel_or_thread(channel_id)
		if channel is None :
			try :
				channel = await guild.fetch_channel(channel_id)
			except (discord.NotFound, discord.Forbidden, discord.InvalidData) as e :
				cls._block(guild, channel_id, e)
				return None
		if not isinstance(channel, discord.abc.Messageable) :
			cls._block(guild, channel_id, "not a channel for messages")
			return None
		return channel

	@classmethod
	def _block(cls, guild: discord.Guild, channel_id: int, reason) -> None :
		cls._blocked[channel_id] = time.monotonic() + BLOCK_SECONDS
		logging.warning(f"Log channel {channel_id} in {guild.id} can't be used, skipping it for an hour: {reason}")
