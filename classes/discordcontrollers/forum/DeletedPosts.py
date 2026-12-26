"""Notices that forum posts were deleted. The bot keeps what it knows about a post for as long as the post exists, and for 180
days after that (RetentionPolicy.py).

Discord says so when it happens (listeners/ForumThreads.py). For posts that were deleted while the bot was offline, the
hourly forum task has queue_checks() look at some posts, those it didn't look at the longest first:

- A post in discord.py's cache exists: that costs nothing. Only open posts are in there, so not being in it means nothing.
- For the others it asks Discord, one post per task in the queue's low lane. Each post gets its turn once a week.
- Only Discord's own answer "unknown channel" counts as deleted. Without access the post is left alone until its next
  turn. After any other error, or a restart before its turn, the next hour picks it again.

When it happened isn't known then, so the 180 days start when the bot finds out.
"""
import logging

import discord

from classes.kernel.Queue import Queue
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.KeepAliveTransactions import KeepAliveTransactions
from database.transactions.SuggestionTransactions import SuggestionTransactions

# Discord's code for a channel or thread that doesn't exist. Without access it's another one (50001, a 403).
UNKNOWN_CHANNEL = 10003
CHECK_EVERY_DAYS = 7
# Every hour, on all servers together. Enough for almost 17,000 posts a week.
MAX_PER_RUN = 100


def post_deleted(thread_id: int) -> None :
	"""A post, or any other thread, no longer exists. The mark comes last: if something fails before it, the check finds the
	post again."""
	KeepAliveTransactions().remove(thread_id)
	SuggestionTransactions().delete(thread_id)
	ForumThreadTransactions().mark_deleted(thread_id=thread_id)


def forum_deleted(forum_id: int) -> None :
	"""A forum no longer exists. Discord sends nothing for the archived posts that go with it."""
	SuggestionTransactions().delete_forum(forum_id)
	ForumThreadTransactions().mark_deleted(forum_id=forum_id)


def queue_checks(bot: discord.Client) -> int :
	"""Called hourly. Returns how many posts Discord will be asked about."""
	guilds = {guild.id : guild for guild in bot.guilds if not guild.unavailable}
	posts = ForumThreadTransactions().to_check(guilds, CHECK_EVERY_DAYS, MAX_PER_RUN)
	open_now = {post.thread_id for post in posts if guilds[post.server_id].get_thread(post.thread_id) is not None}
	if open_now :
		ForumThreadTransactions().mark_checked(open_now)
	unknown = [post.thread_id for post in posts if post.thread_id not in open_now]
	for thread_id in unknown :
		Queue().add(check(bot, thread_id), priority=0)
	return len(unknown)


async def check(bot: discord.Client, thread_id: int) -> None :
	"""Asks Discord whether the post still exists. Queued work."""
	if not ForumThreadTransactions().is_to_check(thread_id, CHECK_EVERY_DAYS) :
		return  # an earlier task did it, or the event came in
	try :
		await bot.fetch_channel(thread_id)
	except discord.NotFound as e :
		if e.code != UNKNOWN_CHANNEL :
			logging.warning(f"Forum post {thread_id}: Discord answered 404 with code {e.code}, so it isn't taken for deleted")
			return
		post_deleted(thread_id)
		logging.info(f"Forum post {thread_id} was deleted while I wasn't looking")
		return
	except discord.Forbidden :
		pass  # it's there, or was; its next turn is in a week
	except (discord.DiscordException, OSError, TimeoutError) as e :
		logging.info(f"Forum post {thread_id} couldn't be checked: {type(e).__name__}")
		return
	ForumThreadTransactions().mark_checked([thread_id])
