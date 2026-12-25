"""Gives members of server networks the roles they miss: right after start-up, then every hour. See
classes/networks/RoleSync.py."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.networks import RoleSync


class NetworkTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.catch_up.start()

	def cog_unload(self) -> None :
		self.catch_up.cancel()

	@tasks.loop(hours=1)
	async def catch_up(self) :
		try :
			await RoleSync.catch_up(self.bot)
		except Exception as e :
			logging.error(f"Catching up with role sync failed: {type(e).__name__}", exc_info=True)

	@catch_up.before_loop
	async def before_catch_up(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(NetworkTask(bot))
