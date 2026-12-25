"""Passes role changes and leaves to the role sync of server networks (classes/networks/RoleSync.py, runbook item 18-2).

Joins go through listeners/MemberJoins.py.
"""
import discord
from discord.ext.commands import Bot, Cog

from classes.networks import RoleSync


class NetworkRoles(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot
		RoleSync.connect(bot)

	@Cog.listener("on_member_update")
	async def on_member_update(self, before: discord.Member, after: discord.Member) :
		RoleSync.changed(self.bot, before, after)

	@Cog.listener("on_raw_member_remove")
	async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) :
		"""The raw event: the other one isn't sent for a member the bot didn't have in memory."""
		RoleSync.left(self.bot, payload.guild_id, payload.user)

	@Cog.listener("on_guild_role_delete")
	async def on_guild_role_delete(self, role: discord.Role) :
		RoleSync.forget_role(role)


async def setup(bot: Bot) :
	await bot.add_cog(NetworkRoles(bot))
