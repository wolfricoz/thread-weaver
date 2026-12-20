"""Keeps forum_threads in step with Discord: a deleted post's row is removed; staff lock changes are noted."""
import discord
from discord import RawThreadDeleteEvent
from discord.ext.commands import Bot, Cog

from classes.discordcontrollers.forum import PostControls
from database.transactions.ForumThreadTransactions import ForumThreadTransactions


class ForumThreads(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_raw_thread_delete")
	async def on_raw_thread_delete(self, payload: RawThreadDeleteEvent) :
		ForumThreadTransactions().delete(payload.thread_id)

	@Cog.listener("on_thread_update")
	async def on_thread_update(self, before: discord.Thread, after: discord.Thread) :
		if before.locked == after.locked or ForumThreadTransactions().get(after.id) is None :
			return
		PostControls.note_lock_change(after.id, after.locked)


async def setup(bot: Bot) :
	await bot.add_cog(ForumThreads(bot))
