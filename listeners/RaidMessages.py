"""Shows every message to raid detection (overhaul item 03-10), which only counts them.

Nothing of a message is kept or logged, and the text isn't looked at. This runs for each message on every server, so it
has to stay without database queries and without calls to Discord.
"""
import logging

import discord
from discord.ext.commands import Bot, Cog

from classes.safety import RaidDetection


class RaidMessages(Cog) :
	"""Counts messages for raid detection."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		try :
			RaidDetection.on_message(message)
		except Exception as e :
			logging.error(f"Raid detection failed for a message: {type(e).__name__}", exc_info=True)


async def setup(bot: Bot) :
	await bot.add_cog(RaidMessages(bot))
