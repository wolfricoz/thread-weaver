"""Counts messages, new forum posts and automod hits for the daily numbers (overhaul item 09-2). See
classes/analytics/Counters.py for what counts and what doesn't.

Forum posts are counted here and not in ThreadAutoMod.py, because that listener stops when the Forums module is off,
and every server is counted.
"""
import discord
from discord.ext.commands import Bot, Cog

from classes.analytics import Counters
from classes.analytics.Counters import Metric
from classes.automod import Engine


def count_hit(hit: Engine.Handled) -> None :
	Counters.bump(hit.guild.id, Metric.AUTOMOD_HITS)


class MessageCounters(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		Engine.on_hit(count_hit)

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		if message.guild is None or message.author.bot or message.webhook_id or message.is_system() :
			return
		if (await Engine.check(message)).removed :
			return
		channel, server_id = message.channel, message.guild.id
		Counters.bump(server_id, Metric.MESSAGES, getattr(channel, "parent_id", None) or channel.id)
		Counters.bump(server_id, Metric.MESSAGE_HOURS, Counters.hour_of_week())
		# A post's first message has the post's own ID.
		if message.id == channel.id and isinstance(getattr(channel, "parent", None), discord.ForumChannel) :
			Counters.bump(server_id, Metric.FORUM_POSTS)


async def setup(bot: Bot) :
	await bot.add_cog(MessageCounters(bot))
