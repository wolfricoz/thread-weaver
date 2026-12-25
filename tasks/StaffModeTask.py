"""Checks staff mode every minute: sessions that are over, roles nobody should have, requests nobody answered."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.staffmode import Watch


class StaffModeTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.look.start()

	def cog_unload(self) -> None :
		self.look.cancel()

	@tasks.loop(minutes=1)
	async def look(self) :
		try :
			await Watch.look_everywhere(self.bot.get_guild)
		except Exception as e :
			logging.error(f"Checking staff mode failed: {type(e).__name__}", exc_info=True)

	@look.before_loop
	async def before_look(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(StaffModeTask(bot))
