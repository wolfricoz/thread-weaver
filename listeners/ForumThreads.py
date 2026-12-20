"""Keeps forum_threads in step with Discord: a deleted post's row is removed."""
from discord import RawThreadDeleteEvent
from discord.ext.commands import Bot, Cog

from database.transactions.ForumThreadTransactions import ForumThreadTransactions


class ForumThreads(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_raw_thread_delete")
	async def on_raw_thread_delete(self, payload: RawThreadDeleteEvent) :
		ForumThreadTransactions().delete(payload.thread_id)


async def setup(bot: Bot) :
	await bot.add_cog(ForumThreads(bot))
