"""Who boosts a server, since when, and when they stopped (section 16, runbook item 16-1).

Discord has no event for a boost. It gives each member a boost date (`premium_since`), which is set while they boost:
listeners/Boosts.py tells changed() when that date changes and left() when a member leaves. The date stays the same
when a booster adds a second boost, so that one isn't seen.

compare() looks at everyone, once an hour and right after start-up (tasks/BoostTask.py). It finds what the events
missed: while the bot was offline, before the module was switched on, or when the database failed.

- started() and ended() are the only places where a boost starts or ends. The database allows one open boost per
  member, so whoever is first saves it and its handlers run once, also when an event and compare() see the same boost.
- To do something with a boost, add a function to ON_START or ON_END on its own line. It is quick: work with Discord
  goes through the queue. If it fails, that is logged and the next one still runs.
- With the module off nobody new is stored, but a boost that was stored still ends. Otherwise its record would stay
  forever. The daily counter goes on for every server, like the others.
- A record goes 90 days after the boost ended or the member left (RetentionPolicy).
"""
import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import discord

from classes.analytics import Counters
from classes.boosts import CustomRoles, Perks, ThankYou
from classes.kernel import Modules
from database.transactions.BoostTransactions import BoostTransactions

# A boost that is older when the bot first sees it isn't new: somebody just switched the module on.
RECENT = timedelta(hours=24)
# Seconds to wait for Discord's list of members.
MEMBERS_TIMEOUT = 60

# Called with the booster, and whether the boost is new.
ON_START: list[Callable[[discord.Member, bool], None]] = [
	Perks.on_start,
	CustomRoles.on_start,
	ThankYou.on_start,
]
# Called with the server's ID, the member's ID, and whether they left the server.
ON_END: list[Callable[[int, int, bool], None]] = [
	Perks.on_end,
	CustomRoles.on_end,
]


# == What the events say ==

def changed(before: discord.Member, after: discord.Member) -> None :
	"""A member changed in some way."""
	if before.premium_since == after.premium_since :
		return
	if before.premium_since is not None :
		ended(after.guild.id, after.id)
	if after.premium_since is not None :
		started(after)


def left(server_id: int, user: discord.User | discord.Member) -> None :
	"""A member left, was kicked or was banned."""
	# In a raid this runs for many members at once: no need to ask the database about one who didn't boost.
	if not isinstance(user, discord.Member) or user.premium_since is not None :
		ended(server_id, user.id, has_left=True)


# == Starting and ending ==

def started(member: discord.Member) -> None :
	"""Saves the boost and runs ON_START, unless it's already known."""
	tracked = Modules.is_enabled(member.guild.id, Modules.BOOSTS)
	if tracked and not BoostTransactions().start(member.guild.id, member.id, member.premium_since) :
		return
	new = datetime.now(timezone.utc) - member.premium_since < RECENT
	if new :
		Counters.bump(member.guild.id, Counters.Metric.BOOSTS)
	if tracked :
		_run(ON_START, member, new)


def ended(server_id: int, member_id: int, has_left: bool = False) -> None :
	"""Ends the open boost, if there is one, and runs ON_END."""
	if BoostTransactions().end(server_id, member_id, has_left) :
		_run(ON_END, server_id, member_id, has_left)


def _run(handlers: list[Callable], *arguments) -> None :
	for handler in handlers :
		try :
			handler(*arguments)
		except Exception as e :
			logging.error(f"{handler.__name__} failed for a boost: {e}", exc_info=True)


# == Comparing ==

async def compare(guild: discord.Guild) -> None :
	"""Makes the open boosts match who boosts now. Does nothing while the server's members aren't known."""
	if not await _members_known(guild) :
		return
	# From here on nothing waits, so no event can come in between.
	stored = BoostTransactions().open_for(guild.id)
	boosting = {member.id : member for member in guild.members if member.premium_since is not None}
	for member_id, since in stored.items() :
		if member_id not in boosting or not _same(boosting[member_id].premium_since, since) :
			ended(guild.id, member_id, has_left=guild.get_member(member_id) is None)
	if Modules.is_enabled(guild.id, Modules.BOOSTS) :
		for member in boosting.values() :
			if member.id not in stored or not _same(member.premium_since, stored[member.id]) :
				started(member)


async def compare_all(bot: discord.Client) -> None :
	for guild in list(bot.guilds) :
		try :
			await compare(guild)
		except Exception as e :
			logging.error(f"Could not compare the boosts of {guild.id}: {e}", exc_info=True)
		await asyncio.sleep(0)


def _same(one: datetime, other: datetime) -> bool :
	return abs(one - other) < timedelta(seconds=1)


async def _members_known(guild: discord.Guild) -> bool :
	"""Whether the bot has the server's full member list. Without it, boosters who aren't loaded yet would look like
	they stopped."""
	if guild.unavailable :  # Discord has an outage
		return False
	if not guild.chunked :
		try :
			await asyncio.wait_for(guild.chunk(), MEMBERS_TIMEOUT)
		except asyncio.TimeoutError :
			logging.warning(f"Discord didn't send the members of {guild.id}; comparing its boosts later")
			return False
	return not guild.unavailable
