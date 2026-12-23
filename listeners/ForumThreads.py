"""Keeps forum_threads in step with Discord: a deleted post's row is removed; staff lock changes are noted;
tag changes go to the tag rules; replies start the nudge ladder over; new posts can be suggestions."""
import discord
from discord import RawThreadDeleteEvent, RawThreadUpdateEvent
from discord.ext.commands import Bot, Cog

from classes.discordcontrollers.forum import KeepAlive, Nudge, PostControls, Sla, TagRules
from classes.engagement import Suggestions
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.KeepAliveTransactions import KeepAliveTransactions
from database.transactions.SuggestionTransactions import SuggestionTransactions


class ForumThreads(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_raw_thread_delete")
	async def on_raw_thread_delete(self, payload: RawThreadDeleteEvent) :
		ForumThreadTransactions().delete(payload.thread_id)
		KeepAliveTransactions().remove(payload.thread_id)
		SuggestionTransactions().delete(payload.thread_id)

	@Cog.listener("on_guild_channel_delete")
	async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) :
		"""Discord sends nothing for the archived posts that go with a forum."""
		if isinstance(channel, discord.ForumChannel) :
			SuggestionTransactions().delete_forum(channel.id)

	@Cog.listener("on_raw_thread_update")
	async def on_raw_thread_update(self, payload: RawThreadUpdateEvent) :
		"""A thread was archived (kept-alive ones open again), or a post that was closed on purpose is open again. The
		raw event, because discord.py has archived threads out of its cache and sends no on_thread_update for them."""
		archived = payload.data.get("thread_metadata", {}).get("archived")
		if archived and Modules.is_enabled(payload.guild_id, Modules.FORUMS) :
			if KeepAlive.Kept(payload.guild_id).covers(payload.thread_id, payload.parent_id) :
				Queue().add(KeepAlive.on_archived(self.bot, payload.guild_id, payload.thread_id, payload.parent_id))
		elif archived is False :
			if ForumThreadTransactions().clear_closed(payload.thread_id) :
				Queue().add(Nudge.on_reopened(self.bot, payload.thread_id))

	@Cog.listener("on_message")
	async def on_message(self, message: discord.Message) :
		"""A member's reply in a forum post starts its quiet time over, and may be the first staff reply. A new post may
		be a suggestion; its first message has the post's own ID."""
		thread = message.channel
		if isinstance(thread, discord.Thread) and message.id == thread.id :
			Suggestions.on_new_post(message)
			return
		if message.author.bot or message.is_system() or not isinstance(thread, discord.Thread) or message.id == thread.id \
				or not isinstance(thread.parent, discord.ForumChannel) :
			return
		if Modules.is_enabled(thread.guild.id, Modules.FORUMS) and not ConfigData().is_ignored(thread) :
			post = ForumThreadTransactions().get(thread.id)
			if post is not None :
				Sla.on_reply(message, post)
				await Nudge.reset(thread, post, at=message.created_at)

	@Cog.listener("on_thread_update")
	async def on_thread_update(self, before: discord.Thread, after: discord.Thread) :
		added = {tag.id for tag in after.applied_tags} - {tag.id for tag in before.applied_tags}
		tags_changed = added or len(after.applied_tags) != len(before.applied_tags)
		if before.locked == after.locked and not tags_changed :
			return
		if ForumThreadTransactions().get(after.id) is None :
			return
		if before.locked != after.locked :
			PostControls.note_lock_change(after.id, after.locked)
		if tags_changed and Modules.is_enabled(after.guild.id, Modules.FORUMS) and not ConfigData().is_ignored(after) :
			Queue().add(TagRules.on_tags_changed(after, added))


async def setup(bot: Bot) :
	await bot.add_cog(ForumThreads(bot))
