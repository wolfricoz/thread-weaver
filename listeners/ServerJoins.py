"""When the bot joins a server: keeps the data of one that adds the bot again within 30 days (classes/support/
ServerPresence.py), and posts the welcome message (Onboarding.py)."""
import discord
from discord.ext.commands import Bot, Cog

from classes.support import Onboarding, ServerPresence


class ServerJoins(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_guild_join")
	async def on_guild_join(self, guild: discord.Guild) :
		ServerPresence.restore(guild.id)
		Onboarding.welcome(guild)


async def setup(bot: Bot) :
	await bot.add_cog(ServerJoins(bot))
