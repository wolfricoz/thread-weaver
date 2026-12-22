"""Keeps the data of a server that adds the bot again within 30 days (classes/support/ServerPresence.py)."""
import discord
from discord.ext.commands import Bot, Cog

from classes.support import ServerPresence


class ServerJoins(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_guild_join")
	async def on_guild_join(self, guild: discord.Guild) :
		ServerPresence.restore(guild.id)


async def setup(bot: Bot) :
	await bot.add_cog(ServerJoins(bot))
