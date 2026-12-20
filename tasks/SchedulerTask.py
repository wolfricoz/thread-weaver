"""Checks for due timed actions every minute (classes/kernel/Scheduler.py)."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.kernel import Scheduler


class SchedulerTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.check_due.start()

	def cog_unload(self) -> None :
		self.check_due.cancel()

	@tasks.loop(minutes=1)
	async def check_due(self) :
		try :
			queued = Scheduler.run_due()
			if queued :
				logging.info(f"Scheduler: queued {queued} due actions")
		except Exception as e :
			logging.error(f"Scheduler check failed: {e}", exc_info=True)

	@check_due.before_loop
	async def before_check_due(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(SchedulerTask(bot))
