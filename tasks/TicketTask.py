"""Asks about quiet tickets and closes them, every hour. See classes/tickets/Tickets.py."""
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.tickets import Tickets
from database.transactions.TicketTransactions import TicketTransactions


class TicketTask(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		self.check_tickets.start()

	def cog_unload(self) -> None :
		self.check_tickets.cancel()

	@tasks.loop(hours=1)
	async def check_tickets(self) :
		TicketTransactions().discard_unfinished()
		for guild in self.bot.guilds :
			try :
				if Modules.is_enabled(guild.id, Modules.TICKETS) :
					Tickets.check_quiet(guild)
			except Exception as e :
				logging.error(f"Checking for quiet tickets in {guild.id} failed: {e}", exc_info=True)

	@check_tickets.error
	async def on_error(self, error: BaseException) :
		"""Without this, one failure ends the loop until the next restart."""
		logging.error(f"Checking for quiet tickets failed: {error}", exc_info=error)
		self.check_tickets.restart()

	@check_tickets.before_loop
	async def before_check_tickets(self) :
		await self.bot.wait_until_ready()


async def setup(bot: Bot) :
	await bot.add_cog(TicketTask(bot))
