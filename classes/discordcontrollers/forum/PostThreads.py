"""Small helpers every forum-post feature shares: finding a post's thread, closing it for good, and marking the
bot's own lock changes."""
from datetime import datetime, timezone

import discord

from database.database import ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions

# Threads the bot is about to lock or unlock itself, so the update listener doesn't take it for a staff action.
bot_locks: set[int] = set()


def expect_lock_change(thread: discord.Thread) -> None :
	"""Call right before the bot changes a thread's lock.

	discord.py only reports an update for a thread it has cached (archived ones usually aren't), so an uncached
	thread is not marked: its mark would never be used up and would hide the next real staff lock."""
	if thread.guild.get_thread(thread.id) is not None :
		bot_locks.add(thread.id)


async def close_post(thread: discord.Thread, reason: str, **changes) -> None :
	"""Closes a post on purpose. Always close posts through this: Discord archives quiet posts by itself, and the
	hourly task opens those again (RESTORE_ARCHIVED); it only leaves posts closed here alone. The mark is cleared
	when the post is opened again, by anyone (listeners/ForumThreads.py). Raises what Discord raises."""
	posts = ForumThreadTransactions()
	# Marked first: keep-alive hears about the closing right away, maybe before Discord answers this edit.
	posts.update(thread.id, closed_at=datetime.now(timezone.utc))
	try :
		await thread.edit(archived=True, reason=reason, **changes)
	except discord.HTTPException :
		posts.update(thread.id, closed_at=None)
		raise
	posts.update(thread.id, closed_at=datetime.now(timezone.utc))


def track_existing(thread: discord.Thread) -> ForumThreads | None :
	"""Starts tracking a post the bot didn't see being made. Its quiet time counts from when it was made; the nudge
	ladder corrects that from its history. The bot's own posts (promoted ones) aren't tracked."""
	if not thread.owner_id or thread.owner_id == getattr(thread.guild.me, "id", None) :
		return None
	ForumThreadTransactions().add(thread.id, thread.guild.id, thread.parent_id, thread.owner_id)
	if thread.created_at :
		ForumThreadTransactions().update(thread.id, last_activity_at=thread.created_at)
	return ForumThreadTransactions().get(thread.id)


async def fetch_thread(client: discord.Client, thread_id: int) -> discord.Thread | None :
	"""The thread from the cache or from Discord; None if it's gone or the bot can't see it."""
	thread = client.get_channel(thread_id)
	if thread is not None :
		return thread
	try :
		return await client.fetch_channel(thread_id)
	except (discord.NotFound, discord.Forbidden) :
		return None
