"""Keeps tickets in step with Discord: a message in one means it isn't quiet, and a deleted thread closes its ticket."""
import discord
from discord.ext.commands import Bot, Cog

from classes.tickets import Tickets
from database.transactions.TicketTransactions import TicketTransactions


class TicketListener(Cog) :
	"""Follows what happens to the threads of tickets."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is not None and isinstance(message.channel, discord.Thread) :
			Tickets.on_message(message)

	@Cog.listener("on_raw_thread_delete")
	async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) :
		"""Also while the module is off, or the member could never open another one."""
		ticket, guild = TicketTransactions().by_thread(payload.thread_id), self.bot.get_guild(payload.guild_id)
		if ticket is not None and guild is not None :
			Tickets.forget(guild, ticket)


async def setup(bot: Bot) :
	await bot.add_cog(TicketListener(bot))
