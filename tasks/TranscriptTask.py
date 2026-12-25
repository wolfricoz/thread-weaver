"""Finishes ticket transcripts that a restart stopped, every hour. See classes/tickets/Transcripts.py."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.tickets import Transcripts


class TranscriptTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.hourly.start()

	def cog_unload(self) -> None :
		self.hourly.cancel()

	@tasks.loop(hours=1)
	async def hourly(self) :
		"""One step failing doesn't stop the others, or the loop."""
		for what, step in (("Making transcripts", Transcripts.catch_up),) :
			try :
				await step(self.bot)
			except Exception as e :
				logging.error(f"{what} failed: {type(e).__name__}", exc_info=True)

	@hourly.before_loop
	async def before_hourly(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(TranscriptTask(bot))
