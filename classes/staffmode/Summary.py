"""What someone did in staff mode, and the summary when it ends (runbook item 17-7).

on_entry() gets every entry of Discord's audit log, and counts what someone in staff mode did, per kind, on their session's
row. For channels and roles it also keeps which ones, up to MAX_TOUCHED. Nothing about members or messages: a kick is only
"members kicked: 1", because the log has the rest already.

The deletions that count for the cap are noted by DeleteCap.py, with their own room on the row: other work can't push them
out. Entries arrive a moment after the fact, so the summary waits LATE seconds, and what still arrives then counts too.
"""
import asyncio
import json
import logging
import time

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Writer import is_own_change
from classes.staffmode import DeleteCap, Sessions
from database.transactions.StaffModeTransactions import StaffModeTransactions

LATE = 5
FORGET = 600  # for a session whose summary never came, because the database was down
MAX_TOUCHED = 25
CHANNELS, ROLES = ("channel_", "overwrite_"), ("role_",)

_ended: dict[Sessions.Member, tuple[float, int]] = {}  # when, and which session


def reset() -> None :
	"""Forgets what is in memory. For tests."""
	_ended.clear()


def on_entry(entry: discord.AuditLogEntry) -> None :
	"""From the audit log. Returns at once."""
	if entry.user_id is None or is_own_change(entry) :
		return
	session_id = _session_of(entry)
	if session_id is None :
		return
	name, target_id = entry.action.name, getattr(entry.target, "id", None)
	kind = "channel" if name.startswith(CHANNELS) else "role" if name.startswith(ROLES) else None
	try :
		StaffModeTransactions().touch(session_id, name, (kind, target_id) if kind and target_id else None, MAX_TOUCHED)
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: an action in {entry.guild.id} couldn't be noted: {type(e).__name__}")


def _session_of(entry: discord.AuditLogEntry) -> int | None :
	"""The session this belongs to, if it isn't noted by the delete cap already."""
	key = entry.guild.id, entry.user_id
	if session := Sessions.running(entry.guild.id).get(entry.user_id) :
		return None if entry.action in DeleteCap.COUNTED else session.id
	when, session_id = _ended.get(key, (0, None))
	if session_id is None or time.monotonic() - when > FORGET :
		return None
	return None if entry.action in DeleteCap.COUNTED and DeleteCap.is_busy(key) else session_id


def ending(guild_id: int, member_id: int, session_id: int) -> None :
	"""A session ends now: what arrives until its summary is posted is still part of it."""
	now = time.monotonic()
	for key in [key for key, (when, _) in _ended.items() if now - when > FORGET] :
		del _ended[key]
	_ended[guild_id, member_id] = now, session_id


async def post(guild: discord.Guild, session_id: int) -> None :
	"""The one summary of a session that ended."""
	await asyncio.sleep(LATE)
	row = StaffModeTransactions().get(session_id)
	if row is None :
		return  # their data was removed
	if _ended.get((guild.id, row.member_id), (0, None))[1] == session_id :
		del _ended[guild.id, row.member_id]
	if row.ended_at is not None :
		LogRouter.post(guild, LogCategory.MODERATION, entries.staff_mode_summary(row, json.loads(row.actions)))
