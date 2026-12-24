"""Refreshes the list of phishing sites every hour (classes/automod/PhishingFeed.py)."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.automod import PhishingFeed


class PhishingFeedTask(Cog) :
	"""Keeps the list of phishing sites up to date. Does nothing while no list is configured."""

	def __init__(self, bot: Bot) :
		self.bot = bot
		if PhishingFeed.sources() :
			self.refresh.start()
		else :
			logging.info("PHISHING_FEED_URLS is empty: the phishing rule has no list to check with")

	def cog_unload(self) -> None :
		self.refresh.cancel()

	@tasks.loop(hours=1)
	async def refresh(self) :
		try :
			await PhishingFeed.refresh()
		except Exception as e :  # an error would end the loop, and with it every later refresh
			logging.error(f"Refreshing the phishing lists failed: {type(e).__name__}", exc_info=True)


async def setup(bot: Bot) :
	await bot.add_cog(PhishingFeedTask(bot))
