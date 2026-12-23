"""Hands new and edited messages to the automod engine (classes/automod/Engine.py), and what it lets through to the
autoresponders (classes/automation/Autoresponders.py). Both decide for themselves whether their module is on."""
from datetime import datetime, timedelta, timezone

import discord
from discord.ext.commands import Bot, Cog

from classes.automation import Autoresponders
from classes.automod import Engine
from classes.automod.rules import Invites

# For a message the bot no longer remembers, an edit is told apart from a link preview by its time.
JUST_EDITED = timedelta(minutes=1)


class AutoModListener(Cog) :
	"""Checks messages, and answers the ones that may stay."""

	def __init__(self, bot: Bot) :
		self.bot = bot
		Invites.bot = bot

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is not None and not (await Engine.check(message)).removed :
			Autoresponders.respond(message)

	@Cog.listener("on_raw_message_edit")
	async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) :
		"""Raw, so that an old message can't be edited into something automod would have removed."""
		before, after = payload.cached_message, payload.message
		if payload.guild_id is None or not Engine.changed(before, after) :
			return
		if before is None and (after.edited_at is None or datetime.now(timezone.utc) - after.edited_at > JUST_EDITED) :
			return
		await Engine.check(after)


async def setup(bot: Bot) :
	await bot.add_cog(AutoModListener(bot))
