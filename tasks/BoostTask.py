"""Compares who boosts each server with what is stored: right after start-up, then every hour. See
classes/boosts/Tracking.py."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.boosts import Tracking


class BoostTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.compare_boosts.start()

	def cog_unload(self) -> None :
		self.compare_boosts.cancel()

	@tasks.loop(hours=1)
	async def compare_boosts(self) :
		try :
			await Tracking.compare_all(self.bot)
		except Exception as e :
			logging.error(f"Comparing boosts failed: {e}", exc_info=True)

	@compare_boosts.before_loop
	async def before_compare_boosts(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(BoostTask(bot))
