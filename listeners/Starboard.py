"""Passes reactions, and starred messages that change or disappear, to classes/engagement/Starboard.py."""
import discord
from discord.ext.commands import Bot, Cog

from classes.engagement import Starboard
from classes.kernel import Scheduler


class StarboardListener(Cog) :
	"""Keeps the starboard in step. Raw events, because most starred messages aren't in memory."""

	def __init__(self, bot: Bot) :
		self.bot = bot
		Scheduler.register(Starboard.REMOVE_KIND, lambda action : Starboard.remove_later(bot, action))

	def _guild(self, guild_id: int | None) -> discord.Guild | None :
		return self.bot.get_guild(guild_id) if guild_id else None

	def _reaction(self, payload, emoji: discord.PartialEmoji | None) -> None :
		if guild := self._guild(payload.guild_id) :
			Starboard.on_reaction(guild, payload.channel_id, payload.message_id, emoji)

	@Cog.listener("on_raw_reaction_add")
	async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) :
		self._reaction(payload, payload.emoji)

	@Cog.listener("on_raw_reaction_remove")
	async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) :
		self._reaction(payload, payload.emoji)

	@Cog.listener("on_raw_reaction_clear")
	async def on_raw_reaction_clear(self, payload: discord.RawReactionClearEvent) :
		self._reaction(payload, None)

	@Cog.listener("on_raw_reaction_clear_emoji")
	async def on_raw_reaction_clear_emoji(self, payload: discord.RawReactionClearEmojiEvent) :
		self._reaction(payload, payload.emoji)

	@Cog.listener("on_raw_message_edit")
	async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) :
		if guild := self._guild(payload.guild_id) :
			Starboard.on_edited(guild, payload.channel_id, payload.message_id)

	@Cog.listener("on_raw_message_delete")
	async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) :
		if guild := self._guild(payload.guild_id) :
			Starboard.on_deleted(guild, {payload.message_id})

	@Cog.listener("on_raw_bulk_message_delete")
	async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) :
		if guild := self._guild(payload.guild_id) :
			Starboard.on_deleted(guild, payload.message_ids)

	@Cog.listener("on_raw_thread_delete")
	async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) :
		if guild := self._guild(payload.guild_id) :
			Starboard.on_channel_deleted(guild, payload.thread_id)

	@Cog.listener("on_guild_channel_delete")
	async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) :
		Starboard.on_channel_deleted(channel.guild, channel.id)


async def setup(bot: Bot) :
	await bot.add_cog(StarboardListener(bot))
