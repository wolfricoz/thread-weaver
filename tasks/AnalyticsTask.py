"""Writes the daily counters (classes/analytics/Counters.py) to the database every minute, and when the bot stops. Also
registers the weekly digest (classes/analytics/Digest.py) and checks every hour that it's booked at the right time.

Closing the bot unloads every cog, both when it runs by itself and as part of the API, so cog_unload() is the last
write.
"""
import logging
from functools import partial

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.analytics import Counters, Digest
from classes.kernel import Scheduler, ServerTime


class AnalyticsTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		Scheduler.register(Digest.KIND, partial(Digest.on_due, bot))
		if Digest.check not in ServerTime.ON_ZONE_CHANGE :
			ServerTime.ON_ZONE_CHANGE.append(Digest.check)
		self.write_counters.start()
		self.check_digests.start()

	def cog_unload(self) -> None :
		self.write_counters.cancel()
		self.check_digests.cancel()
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

	@tasks.loop(hours=1)
	async def check_digests(self) :
		await Digest.check_all(self.bot)

	@check_digests.before_loop
	async def before_check_digests(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(AnalyticsTask(bot))
