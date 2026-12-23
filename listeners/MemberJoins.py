"""Everything that happens when a member joins, in one place (03-10 raid detection, 04-3 logging, 09 counting).

To add something, write a function that takes the member and add it to ON_JOIN on its own line. It

- checks its own module first (`Modules.is_enabled(member.guild.id, ...)`): this listener belongs to none;
- is quick, since in a raid it runs for every join: work with Discord goes through the queue;
- may be async or not. If it fails, that is logged and the next one still runs.

They run in the order of the list, so put what protects the server first.
"""
import inspect
import logging
from collections.abc import Awaitable, Callable

import discord
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.safety import RaidDetection


def log_join(member: discord.Member) -> None :
	if Modules.is_enabled(member.guild.id, Modules.LOGGING) :
		LogRouter.post(member.guild, LogCategory.MEMBERS, entries.member_joined(member))


ON_JOIN: list[Callable[[discord.Member], Awaitable[None] | None]] = [
	RaidDetection.on_join,
	log_join,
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


async def setup(bot: Bot) :
	await bot.add_cog(MemberJoins(bot))
