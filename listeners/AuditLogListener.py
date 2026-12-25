"""New entries in Discord's audit log, in one place (03-8 anti-nuke, 04-3 and 04-4 logging).

To add something, write a function that takes the entry and add it to ON_ENTRY on its own line. It

- checks its own module first (`Modules.is_enabled(entry.guild.id, ...)`): this listener belongs to none;
- returns at once and isn't async, since an attack makes many entries: slow work gets its own task or goes to the queue;
- expects little: `entry.user` can be None (use `entry.user_id`), and `entry.target` a bare object with only an id.

They run in the order of the list, so put what protects the server first. If one fails, that is logged and the next one
still runs. Discord only sends entries to a bot with View Audit Log.
"""
import logging
from collections.abc import Callable

import discord
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.logging import AuditLogs, AuditTrail
from classes.logging.AuditLogs import Place
from classes.safety import AntiNuke, ServerSnapshots
from classes.staffmode import DeleteCap, Givers, Summary


def note_for_member_logs(entry: discord.AuditLogEntry) -> None :
	"""listeners/MemberLogs.py looks up here who changed a member."""
	if Modules.is_enabled(entry.guild.id, Modules.LOGGING) :
		AuditTrail.note(entry)


ON_ENTRY: list[Callable[[discord.AuditLogEntry], None]] = [
	AntiNuke.on_entry,
	DeleteCap.on_entry,
	Givers.on_entry,
	Summary.on_entry,
	note_for_member_logs,
	AuditLogs.on_entry,
]


def _is_logged(guild: discord.Guild | None) -> bool :
	return guild is not None and Modules.is_enabled(guild.id, Modules.LOGGING)


class AuditLogListener(Cog) :
	"""Runs everything in ON_ENTRY for each new audit log entry."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_audit_log_entry_create")
	async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) :
		for handler in ON_ENTRY :
			try :
				handler(entry)
			except Exception as e :
				logging.error(f"{handler.__name__} failed for an audit log entry in {entry.guild.id}: {type(e).__name__}",
				              exc_info=True)

	# The audit log names a channel or thread by its id only, so what the bot loses sight of is remembered for its entry.

	@Cog.listener("on_guild_channel_delete")
	async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) :
		if _is_logged(channel.guild) :
			AuditLogs.gone(channel.guild, Place.of(channel))

	# Not in the audit log, but for the same attack: what a snapshot can still save of channels that are gone.

	@Cog.listener("on_guild_channel_delete")
	async def note_for_snapshots(self, channel: discord.abc.GuildChannel) :
		ServerSnapshots.note_deleted(channel)

	@Cog.listener("on_guild_channel_update")
	async def note_lost_category(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) :
		ServerSnapshots.note_moved(before, after)

	@Cog.listener("on_raw_thread_update")
	async def on_raw_thread_update(self, payload: discord.RawThreadUpdateEvent) :
		"""A thread that was closed is no longer in the bot's memory."""
		guild = self.bot.get_guild(payload.guild_id)
		if _is_logged(guild) :
			AuditLogs.gone(guild, Place.thread(guild, payload.thread_id, payload.data["name"], payload.parent_id,
			                                   payload.thread_type == discord.ChannelType.private_thread))

	@Cog.listener("on_raw_thread_delete")
	async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) :
		guild = self.bot.get_guild(payload.guild_id)
		if _is_logged(guild) :
			name = payload.thread.name if payload.thread else ""
			AuditLogs.gone(guild, Place.thread(guild, payload.thread_id, name, payload.parent_id,
			                                   payload.thread_type == discord.ChannelType.private_thread))


async def setup(bot: Bot) :
	await bot.add_cog(AuditLogListener(bot))
