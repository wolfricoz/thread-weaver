"""Logs deleted and edited messages to the server's own log channel (overhaul item 04-2).

The text comes from discord.py's memory of recent messages (max_messages in main.py). A message that is no longer
there is logged as "content not available". Raw events, because the others aren't sent for those messages.

Message text goes into the log entry and nowhere else: nothing is stored, and an error here is logged by its type
only, since an exception's own text can quote the message.

What happens in a private ticket isn't logged: more people can read the log than the ticket.
"""
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation import Purge
from classes.tickets.common import is_private_ticket
from classes.utility import Sticky

# Discord also reports an update when it adds a link preview or someone pins the message. For a message the bot no
# longer remembers, an edit is told apart by its time: it was made just now.
JUST_EDITED = timedelta(minutes=1)


class MessageLogs(Cog) :
	"""Logs deleted and edited messages."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	def _server(self, payload) -> discord.Guild | None :
		"""The server, or None outside a server, when its Logging module is off, or in a private ticket."""
		if payload.guild_id is None or not Modules.is_enabled(payload.guild_id, Modules.LOGGING) :
			return None
		guild = self.bot.get_guild(payload.guild_id)
		return None if guild is None or is_private_ticket(guild, payload.channel_id) else guild

	@staticmethod
	def _channel(guild: discord.Guild, channel_id: int) :
		"""The channel, or something with its id: the ignore list needs that much."""
		return guild.get_channel_or_thread(channel_id) or discord.Object(channel_id)

	@staticmethod
	def _post(guild: discord.Guild, build, *args) -> None :
		try :
			LogRouter.post(guild, LogCategory.MESSAGES, build(*args))
		except Exception as e :
			logging.error(f"Could not log a message event in {guild.id}: {type(e).__name__}")

	@staticmethod
	def _is_own(guild: discord.Guild, message: discord.Message) -> bool :
		"""The bot tidies and updates its own messages all the time; that isn't news."""
		return guild.me is not None and message.author.id == guild.me.id

	@Cog.listener("on_raw_message_delete")
	async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) :
		if Purge.is_purged(payload.message_id) :  # these get one entry together
			return
		if Sticky.is_own_copy(payload.message_id) :
			return
		guild = self._server(payload)
		if guild is None or (payload.cached_message and self._is_own(guild, payload.cached_message)) :
			return
		self._post(guild, entries.message_deleted, self._channel(guild, payload.channel_id), payload.cached_message)

	@Cog.listener("on_raw_bulk_message_delete")
	async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) :
		"""One entry for all of them. Messages by members on an ignore list are left out of the file."""
		guild = self._server(payload)
		if guild is None :
			return
		shown = [message for message in payload.cached_messages
		         if LogRouter.wants(guild, LogCategory.MESSAGES, member=message.author)]
		if not shown and len(payload.cached_messages) == len(payload.message_ids) :
			return
		self._post(guild, entries.messages_deleted, self._channel(guild, payload.channel_id), shown,
		           len(payload.message_ids))

	@Cog.listener("on_raw_message_edit")
	async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) :
		guild = self._server(payload)
		if guild is None or self._is_own(guild, payload.message) :
			return
		before, after = payload.cached_message, payload.message
		if before is not None :
			removed = {a.id for a in before.attachments} - {a.id for a in after.attachments}
			edited = before.content != after.content or removed
		else :
			edited = after.edited_at is not None and datetime.now(timezone.utc) - after.edited_at < JUST_EDITED
		if edited :
			self._post(guild, entries.message_edited, self._channel(guild, payload.channel_id), before, after)


async def setup(bot: Bot) :
	await bot.add_cog(MessageLogs(bot))
