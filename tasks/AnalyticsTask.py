"""Writes the daily counters (classes/analytics/Counters.py) to the database every minute, and when the bot stops.

Closing the bot unloads every cog, both when it runs by itself and as part of the API, so cog_unload() is the last
write.
"""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.analytics import Counters


class AnalyticsTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.write_counters.start()

	def cog_unload(self) -> None :
		self.write_counters.cancel()
		self._write()

	@staticmethod
	def _write() -> None :
		try :
			Counters.flush()
		except Exception as e :
			logging.error(f"Could not write the daily counters, trying again in a minute: {e}")

	@tasks.loop(minutes=1)
	async def write_counters(self) :
		self._write()


async def setup(bot: Bot) :
	await bot.add_cog(AnalyticsTask(bot))
