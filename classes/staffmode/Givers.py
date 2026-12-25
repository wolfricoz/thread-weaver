"""Who gave someone the Staff mode role or the approver role, from Discord's audit log.

The log entry and the change itself arrive apart, in either order, so who() waits a moment first."""
import asyncio
import time

import discord

from classes.staffmode import Settings

# Seconds to wait for the audit log, and how long an entry is remembered.
WAIT = 3
REMEMBER = 60

_given: dict[tuple[int, int, int], tuple[float, int]] = {}  # server, member, role: when, and by whom


def reset() -> None :
	"""Forgets everything. For tests."""
	_given.clear()


def on_entry(entry: discord.AuditLogEntry) -> None :
	"""From the audit log: remembers who gave one of these roles by hand."""
	if entry.action != discord.AuditLogAction.member_role_update or entry.user_id is None \
			or entry.user_id == getattr(entry.guild.me, "id", None) :
		return
	member_id, now = getattr(entry.target, "id", None), time.monotonic()
	for key in [key for key, (when, _) in _given.items() if now - when > REMEMBER] :
		del _given[key]
	given = {getattr(role, "id", None) for role in getattr(entry.changes.after, "roles", None) or ()}
	for role_id in given & Settings.watched(entry.guild.id) if member_id else () :
		_given[entry.guild.id, member_id, role_id] = now, entry.user_id


async def who(guild_id: int, member_id: int, role_id: int) -> int | None :
	"""The ID of whoever gave it a moment ago. None if Discord didn't say."""
	await asyncio.sleep(WAIT)
	when, giver = _given.pop((guild_id, member_id, role_id), (0, None))
	return giver if giver and time.monotonic() - when < REMEMBER else None
