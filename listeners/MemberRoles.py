"""What has to happen at once when someone's roles change, whatever the log settings are (staff mode, runbook 17-2, 17-4).

This listener belongs to no module: a leftover Staff mode role also comes off while the Safety module is off. Logging role
changes is done in listeners/MemberLogs.py.
"""
import logging

import discord
from discord.ext.commands import Bot, Cog

from classes.staffmode import ApproverGuards, Sessions


class MemberRoles(Cog) :
	"""Keeps staff mode right when members get or lose a role, or leave."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_member_update")
	async def on_member_update(self, before: discord.Member, after: discord.Member) :
		if before.roles == after.roles and before.timed_out_until == after.timed_out_until :
			return
		try :
			ApproverGuards.on_change(before, after)
			await Sessions.check_member(after)
		except Exception as e :
			logging.error(f"Staff mode: a member in {after.guild.id} couldn't be checked: {type(e).__name__}", exc_info=True)

	@Cog.listener("on_raw_member_remove")
	async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) :
		guild = self.bot.get_guild(payload.guild_id)
		if guild is None :
			return
		try :
			await Sessions.left(guild, payload.user.id)
			ApproverGuards.sync(guild)
		except Exception as e :
			logging.error(f"Staff mode: a leave in {guild.id} couldn't be handled: {type(e).__name__}", exc_info=True)


async def setup(bot: Bot) :
	await bot.add_cog(MemberRoles(bot))
