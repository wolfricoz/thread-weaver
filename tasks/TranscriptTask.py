"""Looks after ticket transcripts, every hour: makes the ones that a restart stopped (classes/tickets/Transcripts.py) and
applies how long servers store them (TranscriptRetention.py). For members who asked for erasure, it warns servers
(TranscriptErasure.py) and carries out what is due, so that this doesn't have to wait for the daily task."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.gdpr import Removal
from classes.tickets import TranscriptErasure, TranscriptRetention, Transcripts


class TranscriptTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.hourly.start()

	def cog_unload(self) -> None :
		self.hourly.cancel()

	@tasks.loop(hours=1)
	async def hourly(self) :
		"""One step failing doesn't stop the others, or the loop."""
		for what, step in (("Making transcripts", Transcripts.catch_up),
		                   ("Applying the retention of transcripts", TranscriptRetention.apply_periods),
		                   ("Warning servers about data removals", TranscriptErasure.check),
		                   ("Data removals", lambda bot : Removal.purge_due(bot=bot))) :
			try :
				await step(self.bot)
			except Exception as e :
				logging.error(f"{what} failed: {type(e).__name__}", exc_info=True)

	@hourly.before_loop
	async def before_hourly(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(TranscriptTask(bot))
