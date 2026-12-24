"""Gets the DMs that members send the bot, and keeps them out of the staff's threads. See classes/tickets/Modmail.py."""
import discord
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.tickets import Modmail


class ModmailDMs(Cog) :
	"""Passes members' DMs on to a server's staff."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is None :
			Modmail.on_dm(self.bot, message)

	@Cog.listener("on_thread_member_join")
	async def on_thread_member_join(self, member: discord.ThreadMember) :
		if Modules.is_enabled(member.thread.guild.id, Modules.TICKETS) :
			await Modmail.on_thread_join(member.thread, member.id)


async def setup(bot: Bot) :
	await bot.add_cog(ModmailDMs(bot))
