"""Hands messages to the autoresponders (classes/automation/Autoresponders.py) until the automod engine does (03-4)."""
import discord
from discord.ext.commands import Bot, Cog

from classes.automation import Autoresponders


class AutoresponderListener(Cog) :
	"""Answers new messages that no automod looks at first."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if not Autoresponders.waits_for_automod(message) :
			Autoresponders.respond(message)


async def setup(bot: Bot) :
	await bot.add_cog(AutoresponderListener(bot))
