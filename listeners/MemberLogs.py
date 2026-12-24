"""Logs changes to members: leaving, nickname, roles and timeouts, with who did it where Discord's audit log says so
(overhaul item 04-3). Joins are in listeners/MemberJoins.py.

A kick or ban is logged here as how the member left. The moderation log has its own entry for it (AuditLogs.py), and
this bot's timeouts and kicks are there as cases: if both logs are in one channel, nothing is posted here.
"""
from copy import copy

import discord
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.logging import AuditLogs, AuditTrail, entries
from classes.logging.AuditTrail import Change
from classes.logging.LogRouter import LogCategory, LogRouter

LEFT_HOW = {Change.KICK : "was kicked", Change.BAN : "was banned"}


def _ids(roles) -> set[int] :
	return {role.id for role in roles or ()}


class MemberLogs(Cog) :
	"""Logs members leaving, and changes to nicknames, roles and timeouts."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_raw_member_remove")
	async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) :
		"""The raw event: the other one isn't sent for a member the bot didn't have in memory."""
		if not Modules.is_enabled(payload.guild_id, Modules.LOGGING) :
			return
		guild = self.bot.get_guild(payload.guild_id)
		if guild is not None :
			AuditLogs.left(guild, payload.user)
		if not LogRouter.wants(guild, LogCategory.MEMBERS, member=payload.user) :
			return
		found = await AuditTrail.find(guild, payload.user.id, Change.KICK, Change.BAN)
		how = LEFT_HOW[found[0]] if found else "left"
		if found and AuditLogs.shown_here(found[1]) :
			return
		self._post(guild, found, lambda by, reason : entries.member_left(payload.user, how, by, reason))

	@Cog.listener("on_member_update")
	async def on_member_update(self, before: discord.Member, after: discord.Member) :
		"""Each kind of change gets its own entry. A timeout that runs out sends no event."""
		guild = after.guild
		if not Modules.is_enabled(guild.id, Modules.LOGGING) :
			return
		had, has = _ids(before.roles), _ids(after.roles)
		nick, roles = before.nick != after.nick, had != has
		timeout = before.timed_out_until != after.timed_out_until and (before.is_timed_out() or after.is_timed_out())
		if not (nick or roles or timeout) or not LogRouter.wants(guild, LogCategory.MEMBERS, member=after) :
			return
		# Built before waiting for the audit log: discord.py keeps updating `after`.
		after = copy(after)
		if nick :
			found = await AuditTrail.find(guild, after.id, Change.NICKNAME,
			                              matches=lambda e : getattr(e.changes.after, "nick", None) == after.nick)
			self._post(guild, found, lambda by, reason : entries.nickname_changed(after, before.nick, by, reason))
		if roles :
			added = [role for role in after.roles if role.id not in had]
			removed = [role for role in before.roles if role.id not in has]
			found = await AuditTrail.find(guild, after.id, Change.ROLES, matches=lambda e :
			_ids(getattr(e.changes.after, "roles", ())) == _ids(added)
			and _ids(getattr(e.changes.before, "roles", ())) == _ids(removed))
			self._post(guild, found, lambda by, reason : entries.roles_changed(after, added, removed, by, reason))
		if timeout :
			found = await AuditTrail.find(guild, after.id, Change.TIMEOUT)
			if found and after.is_timed_out() and AuditLogs.shown_here(found[1]) :
				return
			self._post(guild, found, lambda by, reason : entries.timeout_changed(after, by, reason))

	@staticmethod
	def _post(guild: discord.Guild, found, build) -> None :
		"""Posts the entry, unless whoever did it is on an ignore list (such as a bot that hands out roles)."""
		entry = found[1] if found else None
		by = (entry.user or (discord.Object(entry.user_id) if entry.user_id else None)) if entry else None
		if by is not None and not LogRouter.wants(guild, LogCategory.MEMBERS, member=by) :
			return
		LogRouter.post(guild, LogCategory.MEMBERS, build(by, entry.reason if entry else None))


async def setup(bot: Bot) :
	await bot.add_cog(MemberLogs(bot))
