"""Small things tickets and modmail share: finding a thread, private tickets and slowing people down (section 07)."""
import time
from collections import deque

import discord

from database.transactions.TicketTransactions import TicketTransactions


class ThreadGone(Exception) :
	"""A ticket's thread was deleted on Discord."""


async def find_thread(guild: discord.Guild, thread_id: int) -> discord.Thread | None :
	"""The thread, from Discord if it's archived. None if the bot can't see it now; raises ThreadGone if it was deleted."""
	thread = guild.get_thread(thread_id)
	if thread is not None :
		return thread
	try :
		found = await guild.fetch_channel(thread_id)
	except discord.NotFound :
		raise ThreadGone from None
	except (discord.Forbidden, discord.InvalidData) :
		return None
	return found if isinstance(found, discord.Thread) else None


def is_private_ticket(guild: discord.Guild, channel_id: int) -> bool :
	"""Whether this is a private ticket's thread, so nothing said in it may show up elsewhere, such as in the logs.

	The bot makes no private threads for anything else, so this also goes for tickets whose record was deleted. A thread
	that isn't in memory (an archived one) is looked up."""
	channel = guild.get_channel_or_thread(channel_id)
	if channel is None :
		return TicketTransactions().by_thread(channel_id) is not None
	return is_bots_private_thread(channel)


def is_bots_private_thread(channel) -> bool :
	return (isinstance(channel, discord.Thread) and channel.type == discord.ChannelType.private_thread
	        and channel.owner_id == channel.guild.me.id)


class Window :
	"""Allows something `most` times per `seconds` for each key. In memory only, so a restart starts over."""

	def __init__(self, most: int, seconds: float) :
		self.most, self.seconds = most, seconds
		self._times: dict[object, deque[float]] = {}

	def allows(self, key) -> bool :
		"""Counts one, unless there were too many already."""
		now = time.monotonic()
		times = self._times.setdefault(key, deque())
		while times and now - times[0] >= self.seconds :
			times.popleft()
		if len(times) >= self.most :
			return False
		times.append(now)
		if len(self._times) > 5000 :
			self._times = {k : t for k, t in self._times.items() if t and now - t[-1] < self.seconds}
		return True

	def reset(self) -> None :
		self._times.clear()
