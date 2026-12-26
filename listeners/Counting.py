"""Passes messages in counting channels, and what happens to them, to classes/engagement/Counting.py."""
import discord
from discord.ext.commands import Bot, Cog

from classes.automod import Engine
from classes.engagement import Counting
from classes.kernel import Scheduler
from database.transactions.CountingTransactions import CountingTransactions


class CountingListener(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		Scheduler.register(Counting.RUINED_KIND, lambda action : Counting.end_role(bot, action))

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is None or message.author.bot or message.webhook_id or message.is_system() :
			return
		if message.channel.id in Counting.channels() and (await Engine.check(message)).removed :
			return  # a number that automod removes doesn't count
		Counting.on_message(message)

	def _deleted(self, guild_id: int | None, channel_id: int, message_ids: set[int]) -> None :
		guild = self.bot.get_guild(guild_id) if guild_id else None
		if guild is not None :
			Counting.on_deleted(guild, channel_id, message_ids)

	@Cog.listener("on_raw_message_delete")
	async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) :
		self._deleted(payload.guild_id, payload.channel_id, {payload.message_id})

	@Cog.listener("on_raw_bulk_message_delete")
	async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) :
		self._deleted(payload.guild_id, payload.channel_id, payload.message_ids)

	@Cog.listener("on_raw_message_edit")
	async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) :
		guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
		if guild is not None :
			Counting.on_edited(guild, payload.message)

	@Cog.listener("on_guild_channel_delete")
	async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) :
		if channel.id in Counting.channels() :
			CountingTransactions().remove(channel.id)
			Counting.forget()


async def setup(bot: Bot) :
	await bot.add_cog(CountingListener(bot))
