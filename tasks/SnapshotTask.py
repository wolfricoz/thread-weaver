"""Takes each server's daily channel snapshot, at the server's own time of day. See classes/safety/ServerSnapshots.py."""
import asyncio
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog
from sqlalchemy.exc import SQLAlchemyError

from classes.safety import ServerSnapshots
from classes.safety.Snapshots import DAILY
from database.exceptions.CommitError import CommitError

# Seconds between two servers, so many at once don't hold up the bot.
PAUSE = 0.5


class SnapshotTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.take_daily.start()

	def cog_unload(self) -> None :
		self.take_daily.cancel()

	@tasks.loop(minutes=10)
	async def take_daily(self) :
		try :
			for guild in ServerSnapshots.due(self.bot.guilds) :
				self._take(guild)
				await asyncio.sleep(PAUSE)
		except Exception as e :
			logging.error(f"Taking the daily channel snapshots failed: {type(e).__name__}", exc_info=True)

	@staticmethod
	def _take(guild) -> None :
		"""One server that fails is tried again in the next round, and doesn't stop the others."""
		try :
			if not guild.unavailable :
				ServerSnapshots.take(guild, DAILY)
		except (CommitError, SQLAlchemyError) as e :
			logging.error(f"The daily channel snapshot of {guild.id} couldn't be saved: {type(e).__name__}")
		except Exception as e :
			logging.error(f"The daily channel snapshot of {guild.id} failed: {type(e).__name__}", exc_info=True)

	@take_daily.before_loop
	async def before_take_daily(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(SnapshotTask(bot))
