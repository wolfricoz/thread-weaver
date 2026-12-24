"""What locks by hand (ChannelLocks.py) and scheduled locks (LockSchedules.py) say, and the messages they post."""
from collections.abc import Iterable

import discord

from classes.kernel.Queue import Queue
from classes.permissions.Roles import safe_name

SHOWN = 5

Channel = discord.abc.GuildChannel


def name_of(channel: Channel) -> str :
	"""A channel's name for the log."""
	return safe_name(channel.name) if isinstance(channel, discord.CategoryChannel) else f"#{safe_name(channel.name)}"


def names_of(channels: list[Channel]) -> str :
	more = f" and {len(channels) - SHOWN} more" if len(channels) > SHOWN else ""
	return ", ".join(map(name_of, channels[:SHOWN])) + more


def failures(failed: list[tuple[Channel, str]], verb: str, start: str = "I couldn't") -> list[str] :
	"""A line for each channel that couldn't be done."""
	lines = [f"❌ {start} {verb} {channel.mention}: {reason}." for channel, reason in failed[:SHOWN]]
	return lines + ([f"❌ And {len(failed) - SHOWN} more channels."] if len(failed) > SHOWN else [])


def announce(channels: Iterable[Channel], text: str) -> None :
	"""Posts staff's message in the text channels among these. The bot can still write in a channel it locked."""
	if text.strip() :
		for channel in channels :
			if isinstance(channel, discord.TextChannel) :
				Queue().add(_post(channel, text))


async def _post(channel: discord.TextChannel, text: str) -> None :
	await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
