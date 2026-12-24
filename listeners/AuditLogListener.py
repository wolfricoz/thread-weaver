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
from classes.logging import AuditTrail
from classes.safety import AntiNuke


def note_for_member_logs(entry: discord.AuditLogEntry) -> None :
	"""listeners/MemberLogs.py looks up here who changed a member."""
	if Modules.is_enabled(entry.guild.id, Modules.LOGGING) :
		AuditTrail.note(entry)


ON_ENTRY: list[Callable[[discord.AuditLogEntry], None]] = [
	AntiNuke.on_entry,
	note_for_member_logs,
]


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


async def setup(bot: Bot) :
	await bot.add_cog(AuditLogListener(bot))
