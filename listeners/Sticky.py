"""Tells classes/utility/Sticky.py when someone posts in a channel with a sticky message."""
import logging

import discord
from discord.ext.commands import Bot, Cog

from classes.automod import Engine
from classes.utility import Sticky


class StickyListener(Cog) :
	"""Keeps sticky messages at the bottom of their channel."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is None or message.author.bot or message.webhook_id or not Sticky.is_active(message.channel.id) :
			return
		if not message.is_system() and (await Engine.check(message)).removed :
			return
		Sticky.saw(message.channel, message.id)

	@Cog.listener("on_ready")
	async def on_ready(self) :
		"""For the messages that came in while the bot was away."""
		for guild in list(self.bot.guilds) :
			try :
				Sticky.catch_up(guild)
			except Exception as e :
				logging.error(f"The sticky messages of {guild.id} couldn't be checked: {type(e).__name__}", exc_info=True)

	@Cog.listener("on_guild_channel_delete")
	async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) :
		if channel.id in Sticky.places() :
			Sticky.remove(channel.id)


async def setup(bot: Bot) :
	await bot.add_cog(StickyListener(bot))
