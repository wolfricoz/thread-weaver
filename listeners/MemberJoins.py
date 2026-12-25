"""Everything that happens when a member joins, in one place (03-10 raid detection, 04-3 logging, 09-2 counting).

To add something, write a function that takes the member and add it to ON_JOIN on its own line. It

- checks its own module first (`Modules.is_enabled(member.guild.id, ...)`): this listener belongs to none;
- is quick, since in a raid it runs for every join: work with Discord goes through the queue;
- may be async or not. If it fails, that is logged and the next one still runs.

They run in the order of the list, so put what protects the server first. Members leaving are only counted here.
"""
import inspect
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

import discord
from discord.ext.commands import Bot, Cog

from classes.analytics import Counters
from classes.analytics.Counters import Metric
from classes.kernel import Modules
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.networks import RoleSync
from classes.safety import RaidDetection
from classes.staffmode import Sessions

# Leaving this soon after joining is an early leave.
EARLY = timedelta(days=7)


def log_join(member: discord.Member) -> None :
	if Modules.is_enabled(member.guild.id, Modules.LOGGING) :
		LogRouter.post(member.guild, LogCategory.MEMBERS, entries.member_joined(member))


def count_join(member: discord.Member) -> None :
	if not member.bot :
		Counters.bump(member.guild.id, Metric.JOINS)


def count_leave(server_id: int, user: discord.User | discord.Member) -> None :
	"""Discord only gives the join date of a member the bot had in memory; without it, a leave isn't an early one."""
	if user.bot :
		return
	Counters.bump(server_id, Metric.LEAVES)
	joined = getattr(user, "joined_at", None)
	if joined is not None and datetime.now(timezone.utc) - joined < EARLY :
		Counters.bump(server_id, Metric.EARLY_LEAVES)


ON_JOIN: list[Callable[[discord.Member], Awaitable[None] | None]] = [
	RaidDetection.on_join,
	Sessions.on_join,
	log_join,
	count_join,
	RoleSync.joined,
]


class MemberJoins(Cog) :
	"""Runs everything in ON_JOIN for each member who joins."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_member_join")
	async def on_member_join(self, member: discord.Member) :
		for handler in ON_JOIN :
			try :
				result = handler(member)
				if inspect.isawaitable(result) :
					await result
			except Exception as e :
				logging.error(f"{handler.__name__} failed for a join in {member.guild.id}: {e}", exc_info=True)

	@Cog.listener("on_raw_member_remove")
	async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) :
		"""The raw event: the other one isn't sent for a member the bot didn't have in memory."""
		count_leave(payload.guild_id, payload.user)


async def setup(bot: Bot) :
	await bot.add_cog(MemberJoins(bot))
