"""Notices members who start or stop boosting (classes/boosts/Tracking.py, overhaul item 16-1).

The module's switch is checked in Tracking: a boost that was stored also ends while the module is off.
"""
import discord
from discord.ext.commands import Bot, Cog

from classes.boosts import Tracking


class BoostListener(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_member_update")
	async def on_member_update(self, before: discord.Member, after: discord.Member) :
		Tracking.changed(before, after)

	@Cog.listener("on_raw_member_remove")
	async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) :
		"""The raw event: the other one isn't sent for a member the bot didn't have in memory."""
		Tracking.left(payload.guild_id, payload.user)


async def setup(bot: Bot) :
	await bot.add_cog(BoostListener(bot))
