"""Who changed a member: matches member events with Discord's audit log.

Discord tells a bot *that* a member changed in one event and *who* did it in another (the audit log entry), a moment
earlier or later. The entries are kept here for a few seconds, in memory only:

	AuditTrail.note(entry)                                          # from an on_audit_log_entry_create listener
	entry = await AuditTrail.find(guild, member.id, Change.ROLES)   # waits up to WAIT seconds, None if there is none

No calls to Discord are made, so a server-wide role change can't run into rate limits. The bot needs View Audit Log;
without it there is nothing to wait for. Each entry answers once per kind of change.

Used by listeners/MemberLogs.py, which also feeds it. Anti-nuke's listener (03-8) hears the same event.
"""
import asyncio
import time
from collections import deque
from collections.abc import Callable
from enum import StrEnum

import discord
from discord import AuditLogAction

# How long to wait for an entry that hasn't arrived, and how long one is kept for its event.
WAIT = 2.0
STEP = 0.25
KEEP = 10.0


class Change(StrEnum) :
	"""The changes to a member that the audit log can explain."""
	NICKNAME = "nickname"
	ROLES = "roles"
	TIMEOUT = "timeout"
	KICK = "kick"
	BAN = "ban"


Key = tuple[int, int, Change]

_entries: dict[Key, list[discord.AuditLogEntry]] = {}
_expiry: deque[tuple[float, Key, discord.AuditLogEntry]] = deque()


def _changes(entry: discord.AuditLogEntry) -> list[Change] :
	match entry.action :
		case AuditLogAction.kick :
			return [Change.KICK]
		case AuditLogAction.ban :
			return [Change.BAN]
		case AuditLogAction.member_role_update :
			return [Change.ROLES]
		case AuditLogAction.member_update :
			changed = entry.changes
			return [change for change, name in ((Change.NICKNAME, "nick"), (Change.TIMEOUT, "timed_out_until"))
			        if hasattr(changed.before, name) or hasattr(changed.after, name)]
	return []


def note(entry: discord.AuditLogEntry) -> None :
	"""Remembers an entry for a few seconds, if it's about a change to a member."""
	now = time.monotonic()
	_forget(now)
	changes = _changes(entry)
	target_id = getattr(entry.target, "id", None) if changes else None
	if target_id is None :
		return
	for change in changes :
		key = (entry.guild.id, target_id, change)
		_entries.setdefault(key, []).append(entry)
		_expiry.append((now + KEEP, key, entry))


def take(guild_id: int, target_id: int, changes: tuple[Change, ...],
         matches: Callable[[discord.AuditLogEntry], bool] | None = None) -> tuple[Change, discord.AuditLogEntry] | None :
	"""The entry for one of these changes if it's here, oldest first. It isn't given out again."""
	_forget(time.monotonic())
	for change in changes :
		key = (guild_id, target_id, change)
		for entry in _entries.get(key, ()) :
			if matches is None or matches(entry) :
				_drop(key, entry)
				return change, entry
	return None


async def find(guild: discord.Guild, target_id: int, *changes: Change,
               matches: Callable[[discord.AuditLogEntry], bool] | None = None) -> tuple[Change, discord.AuditLogEntry] | None :
	"""The entry for one of these changes, waiting a moment for it to arrive. None if Discord doesn't give one."""
	if guild.me is None or not guild.me.guild_permissions.view_audit_log :
		return None
	give_up = time.monotonic() + WAIT
	while (found := take(guild.id, target_id, changes, matches)) is None :
		if time.monotonic() >= give_up :
			return None
		await asyncio.sleep(STEP)
	return found


def reset() -> None :
	"""Forgets everything. For tests."""
	_entries.clear()
	_expiry.clear()


def _forget(now: float) -> None :
	while _expiry and _expiry[0][0] <= now :
		_, key, entry = _expiry.popleft()
		_drop(key, entry)


def _drop(key: Key, entry: discord.AuditLogEntry) -> None :
	left = [other for other in _entries.get(key, ()) if other is not entry]
	if left :
		_entries[key] = left
	else :
		_entries.pop(key, None)
