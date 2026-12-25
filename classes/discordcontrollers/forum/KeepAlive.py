"""Thread keep-alive (section 02, roadmap item T1; runbook item 02-8).

Staff pick threads, or a whole channel or forum, with /keepalive. When one of those threads is archived, the bot
opens it again at once. The hourly forum task catches the ones that were archived while the bot was down; in a kept
channel that only covers threads archived after the channel was added, so old threads aren't dug up.

Discord doesn't say who archived a thread, so closing a kept-alive thread by hand also opens it again: remove it
from /keepalive first. Solved posts and posts closed through the bot stay closed.

Free servers can keep 25 threads open. A kept channel counts for the threads in it that are open.
"""
import logging

import discord

from classes.automation.common import Refused
from classes.discordcontrollers.forum.PostThreads import fetch_thread
from classes.discordcontrollers.forum.Solved import PermissionNotice
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Queue import Queue
from classes.tickets.common import is_bots_private_thread
from database.database import KeepAlive
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.KeepAliveTransactions import KeepAliveTransactions
from database.transactions.TicketTransactions import TicketTransactions

FREE_LIMIT = 25
# Discord allows 1000 open threads per server; the restore of archived posts stops at the same number.
SERVER_LIMIT = 950


class Kept :
	"""A server's keep-alive entries, and whether a thread is one of them."""

	def __init__(self, guild_id: int) :
		self.entries: list[KeepAlive] = KeepAliveTransactions().for_server(guild_id)
		self.threads = {entry.target_id for entry in self.entries if not entry.is_channel}
		self.channels = {entry.target_id : entry for entry in self.entries if entry.is_channel}

	def covers(self, thread_id: int, parent_id: int | None) -> bool :
		return thread_id in self.threads or parent_id in self.channels

	def open_count(self, guild: discord.Guild) -> int :
		return sum(self.covers(thread.id, thread.parent_id) for thread in guild.threads)


def used(guild: discord.Guild, kept: Kept) -> int :
	"""How much of the free limit is in use: every picked thread, plus the open threads in kept channels."""
	return len(kept.threads) + sum(t.parent_id in kept.channels and t.id not in kept.threads for t in guild.threads)


def over_limit(guild: discord.Guild, extra: int) -> bool :
	return not AccessControl().is_premium(guild.id) and used(guild, Kept(guild.id)) + extra > FREE_LIMIT


def stays_closed(thread_id: int) -> bool :
	"""Solved, or closed through the bot."""
	post = ForumThreadTransactions().get(thread_id)
	return post is not None and (post.solved_at is not None or post.closed_at is not None)


async def add(guild: discord.Guild, target: discord.Thread | discord.abc.GuildChannel, added_by: int) -> None :
	"""Keeps a thread, or every thread in a channel, open from now on. Raises Refused with the reason."""
	is_channel = not isinstance(target, discord.Thread)
	kept = Kept(guild.id)
	if target.id in (kept.channels if is_channel else kept.threads) :
		raise Refused(f"{target.mention} is already kept alive.")
	if not is_channel and stays_closed(target.id) :
		raise Refused("This post is solved or closed. Reopen it first.")
	extra = sum(t.id not in kept.threads for t in target.threads) if is_channel else 1
	if not is_channel and target.parent_id in kept.channels :
		raise Refused(f"Every thread in <#{target.parent_id}> is already kept alive.")
	if over_limit(guild, extra) :
		raise Refused(f"Free servers can keep {FREE_LIMIT} threads open. {used(guild, kept)} are in use and this would "
		              f"add {extra}. Premium has no limit.")
	KeepAliveTransactions().add(target.id, guild.id, is_channel, added_by)
	if not is_channel and target.archived :
		await open_again(target, Kept(guild.id))


def remove(guild_id: int, target_id: int) -> bool :
	"""False if it isn't on this server's list."""
	mine = {entry.target_id for entry in KeepAliveTransactions().for_server(guild_id)}
	return target_id in mine and KeepAliveTransactions().remove(target_id)


async def on_archived(bot: discord.Client, guild_id: int, thread_id: int, parent_id: int | None) -> None :
	"""A thread was archived: opens it again if it's kept alive."""
	guild = bot.get_guild(guild_id)
	if guild is None :
		return
	kept = Kept(guild_id)
	if not kept.covers(thread_id, parent_id) or stays_closed(thread_id) :
		return
	thread = await fetch_thread(bot, thread_id)
	if thread is not None :
		await open_again(thread, kept)


def _is_closed_ticket(thread: discord.Thread) -> bool :
	"""A private ticket in a kept channel stays closed, also when its record was deleted. (One in a forum is a post that
	was closed with close_post().)"""
	if not is_bots_private_thread(thread) :
		return False
	ticket = TicketTransactions().by_thread(thread.id)
	return ticket is None or ticket.closed_at is not None


async def open_again(thread: discord.Thread, kept: Kept) -> bool :
	guild = thread.guild
	if not thread.archived or _is_closed_ticket(thread) :
		return False
	if len(guild.threads) >= SERVER_LIMIT :
		logging.info(f"{guild.id} has too many open threads; not keeping {thread.id} alive")
		return False
	if not AccessControl().is_premium(guild.id) and kept.open_count(guild) >= FREE_LIMIT :
		return False
	try :
		await thread.edit(archived=False, reason="Keep-alive")
	except discord.Forbidden :
		await PermissionNotice.notify(guild, channel=thread.parent or thread, missing=["manage_threads"],
		                              purpose="keep threads open")
		return False
	return True


async def sweep(bot: discord.Client, guild: discord.Guild) -> None :
	"""Opens kept-alive threads that were archived while the bot wasn't looking. Called hourly."""
	kept = Kept(guild.id)
	for thread_id in kept.threads :
		# Open threads are in discord.py's cache; archived ones aren't.
		if guild.get_thread(thread_id) is None and not stays_closed(thread_id) :
			thread = await fetch_thread(bot, thread_id)
			if thread is not None :
				await open_again(thread, kept)
	for channel_id, entry in kept.channels.items() :
		channel = guild.get_channel(channel_id)
		if channel is None :
			continue
		try :
			archived = []
			async for thread in channel.archived_threads(limit=None) :  # most recently archived first
				if thread.archive_timestamp <= entry.created_at :
					break
				archived.append(thread)
		except discord.Forbidden :
			await PermissionNotice.notify(guild, channel=channel, missing=["read_message_history"],
			                              purpose="find archived threads to keep open")
			continue
		for thread in archived :
			if not stays_closed(thread.id) :
				await open_again(thread, kept)


def queue_sweep(bot: discord.Client, guild: discord.Guild) -> None :
	if KeepAliveTransactions().for_server(guild.id) :
		Queue().add(sweep(bot, guild), priority=0)
