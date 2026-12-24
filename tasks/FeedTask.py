"""Starts the checks of the feeds that are due, every minute. See classes/feeds/Poller.py."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.feeds import Poller


class FeedTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.check_feeds.start()

	def cog_unload(self) -> None :
		self.check_feeds.cancel()

	@tasks.loop(minutes=1)
	async def check_feeds(self) :
		try :
			Poller.start_due(self.bot)
		except Exception as e :
			logging.error(f"Starting the feed checks failed: {e}", exc_info=True)

	@check_feeds.before_loop
	async def before_check_feeds(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(FeedTask(bot))
