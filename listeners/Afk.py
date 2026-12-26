"""Watches for members who are away: replies to mentions, and notices when they're back (classes/utility/Afk.py)."""
import discord
from discord.ext.commands import Bot, Cog

from classes.support import RetentionPolicy
from classes.utility import Afk


class AfkListener(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def cog_load(self) -> None :
		Afk.load()
		RetentionPolicy.register("AFK statuses", Afk.RETENTION_DAYS, lambda days : Afk.expire(self.bot, days))

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is None or message.author.bot or message.webhook_id or message.is_system() :
			return
		Afk.on_message(message)

	@Cog.listener("on_raw_member_remove")
	async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) :
		Afk.forget(payload.guild_id, payload.user.id)

	@Cog.listener("on_guild_remove")
	async def on_guild_remove(self, guild: discord.Guild) :
		Afk.forget(guild.id)


async def setup(bot: Bot) :
	await bot.add_cog(AfkListener(bot))
