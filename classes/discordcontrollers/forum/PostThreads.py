"""Small helpers every forum-post feature shares: finding a post's thread, and marking the bot's own lock changes."""
import discord

# Threads the bot is about to lock or unlock itself, so the update listener doesn't take it for a staff action.
bot_locks: set[int] = set()


def expect_lock_change(thread: discord.Thread) -> None :
	"""Call right before the bot changes a thread's lock.

	discord.py only reports an update for a thread it has cached (archived ones usually aren't), so an uncached
	thread is not marked: its mark would never be used up and would hide the next real staff lock."""
	if thread.guild.get_thread(thread.id) is not None :
		bot_locks.add(thread.id)


async def fetch_thread(client: discord.Client, thread_id: int) -> discord.Thread | None :
	"""The thread from the cache or from Discord; None if it's gone or the bot can't see it."""
	thread = client.get_channel(thread_id)
	if thread is not None :
		return thread
	try :
		return await client.fetch_channel(thread_id)
	except (discord.NotFound, discord.Forbidden) :
		return None
