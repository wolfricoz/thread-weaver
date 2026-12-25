"""The delete cap: someone in staff mode who deletes too much loses it at once (runbook item 17-5).

Every channel, role or webhook that someone in staff mode deletes counts, over the owner's window. One more than the cap:

1. their session ends and the role comes off, through the fastlane;
2. the owner and the alert channel hear about it;
3. the channels they deleted within the window come back, from the snapshot that was taken when their staff mode started.
   What they still managed to delete in the first moments comes back too.

- It doesn't need anti-nuke: that can be off, or trust this member. Both can respond to the same attack: whoever comes
  first takes the role, and a channel never comes back twice (ChannelRestore).
- It counts per person, not per session: ending staff mode and starting again doesn't reset it. Each deletion is on the
  session's row, so it counts across a restart too.
- What the bot deletes itself doesn't count. A channel hidden with /staffmode delete does (StrictMode.py), and comes back.
- Roles and webhooks count, but there is no copy of them to restore.
"""
import asyncio
import json
import logging
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime, timezone

import discord
from discord import AuditLogAction
from sqlalchemy.exc import SQLAlchemyError

from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Dangerous import is_dangerous
from classes.permissions.Roles import safe_name
from classes.permissions.Writer import is_own_change
from classes.safety import Alerts, ChannelRestore, ServerSnapshots, Snapshots
from classes.safety.Background import spawn
from classes.safety.ChannelRestore import Restored, RestoreError
from classes.safety.Snapshots import Snapshot
from classes.staffmode import Sessions, Settings
from classes.staffmode.Sessions import log
from database.transactions.StaffModeTransactions import REVOKED, StaffModeTransactions

COUNTED = {
	AuditLogAction.channel_delete : "channel",
	AuditLogAction.role_delete    : "role",
	AuditLogAction.webhook_delete : "webhook",
}
MAX_TARGETS = 50  # deletions kept per session
# After the role came off: seconds until the last deletions are in the audit log, and how often to look for more.
SETTLE = 3
ROUNDS = 3

Deleted = tuple[float, str, int]  # when (Unix time), what, its ID
_deleted: dict[Sessions.Member, list[Deleted]] = {}
_caught: dict[Sessions.Member, int] = {}  # the session that stop() is busy with


def reset() -> None :
	"""Forgets what is in memory. For tests."""
	_deleted.clear()
	_caught.clear()


def _now() -> float :
	return Sessions.now().timestamp()


# == Counting ==

def on_entry(entry: discord.AuditLogEntry) -> None :
	"""Looks at a new audit log entry. Returns at once: stopping someone runs on its own."""
	what = COUNTED.get(entry.action)
	if what is None or entry.user_id is None or is_own_change(entry) :
		return
	guild, key = entry.guild, (entry.guild.id, entry.user_id)
	session = Sessions.running(guild.id).get(entry.user_id)
	session_id = session.id if session else _caught.get(key)
	if session_id is None :
		return
	number = count(guild, entry.user_id, session_id, entry.action.name, what, getattr(entry.target, "id", None) or 0)
	# If stop() is busy with this session, it picks this one up. A new session of the same member is stopped by itself.
	if number > Settings.cap(guild.id) and _caught.get(key) != session_id :
		_caught[key] = session_id
		spawn(stop(guild, entry.user_id, session_id), "the delete cap")


def count(guild: discord.Guild, member_id: int, session_id: int, action: str, what: str, target_id: int) -> int :
	"""Notes one deletion. Returns how many there are now within the window."""
	key, now = (guild.id, member_id), _now()
	_deleted[key] = [*_known(key, now - Settings.window(guild.id).total_seconds()), (now, what, target_id)]
	try :
		StaffModeTransactions().note(session_id, action, int(now), (what, target_id), MAX_TARGETS)
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: a deletion in {guild.id} couldn't be saved: {type(e).__name__}")
	return len(_deleted[key])


def has_room(guild: discord.Guild, member_id: int) -> bool :
	"""Whether this member can delete one more without passing the cap. For strict mode, which refuses instead."""
	since = _now() - Settings.window(guild.id).total_seconds()
	return len(_known((guild.id, member_id), since)) < Settings.cap(guild.id)


def is_busy(key: Sessions.Member) -> bool :
	"""Whether this member is being stopped now: on_entry() then also notes what they deleted at the last moment."""
	return key in _caught


def _known(key: Sessions.Member, since: float) -> list[Deleted] :
	"""What they deleted since then. After a restart it comes from their sessions."""
	if key not in _deleted :
		_forget_old()
		_deleted[key] = _saved(key, since)
	return [found for found in _deleted[key] if found[0] > since]


def _saved(key: Sessions.Member, since: float) -> list[Deleted] :
	try :
		rows = StaffModeTransactions().recent(*key, datetime.fromtimestamp(since, timezone.utc))
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: earlier deletions in {key[0]} can't be read: {type(e).__name__}")
		return []
	return [(when, what, target_id) for row in rows for _, what, target_id, when in json.loads(row.actions).get("targets", [])]


def _forget_old() -> None :
	oldest = _now() - Settings.MAX_WINDOW * 60
	for key in [key for key, found in _deleted.items() if not found or found[-1][0] < oldest] :
		_deleted.pop(key)


# == Stopping them ==

async def stop(guild: discord.Guild, member_id: int, session_id: int) -> None :
	"""The role first, then the alert, then the channels."""
	key = guild.id, member_id
	since = _now() - Settings.window(guild.id).total_seconds()
	most, minutes = Settings.cap(guild.id), int(Settings.window(guild.id).total_seconds() // 60)
	await Sessions.end(guild, member_id, REVOKED, f"they deleted more than {most} channels, roles or webhooks within {minutes} "
	                                              f"minutes")
	member = guild.get_member(member_id)
	who = f"<@{member_id}>" + (f" ({safe_name(str(member))})" if member else "")
	lines = [f"🚨 **Staff mode:** {who} deleted {_count(_known(key, since))} within {minutes} minutes, more than the {most} you "
	         f"allow. I ended their staff mode.", *_still_dangerous(guild, member)]
	if any(what == "channel" for _, what, _ in _known(key, since)) :
		lines.append("I'm bringing the channels back now. You get another message when that's done.")
	log(guild, "\n".join(lines))
	Alerts.send(guild, "\n".join(lines))
	from classes.staffmode import StrictMode  # it uses this file
	try :
		await StrictMode.undo_by(guild, member_id)
		await _restore(guild, key, since)
	finally :
		if _caught.get(key) == session_id :
			_caught.pop(key)
			_deleted.pop(key, None)  # the database has them, for a next session


def _count(found: Iterable[Deleted]) -> str :
	kinds = [what for _, what, _ in found]
	return ", ".join(f"{kinds.count(kind)} {kind}{'' if kinds.count(kind) == 1 else 's'}"
	                 for kind in COUNTED.values() if kind in kinds)


def _still_dangerous(guild: discord.Guild, member: discord.Member | None) -> list[str] :
	"""Their other roles can give the same power, and those aren't staff mode's to take."""
	if member is None :
		return []
	left = [role for role in member.roles if is_dangerous(role) and role.id != Settings.role_id(guild.id)]
	if not left :
		return []
	return [f"❗ They still have staff permissions through {', '.join(f'**{safe_name(role.name)}**' for role in left[:10])}. If you "
	        f"don't trust this, take those roles away now, or kick them if it's a bot."]


# == Bringing the channels back ==

async def _restore(guild: discord.Guild, key: Sessions.Member, since: float) -> None :
	done: set[int] = set()
	result, problems, snapshot = Restored(), [], None
	for _ in range(ROUNDS) :
		await asyncio.sleep(SETTLE)
		todo = {target_id for _, what, target_id in _known(key, since) if what == "channel" and target_id} - done
		if not todo :
			break
		done |= todo
		try :
			snapshot, missing = _snapshot(guild, key, todo)
			if missing :
				problems.append(f"I have no copy of {missing} of the channels.")
			if snapshot is not None :
				found = await _patiently(guild, snapshot)
				result.made += found.made
				result.failed += found.failed
				result.notes += found.notes
		except (RestoreError, SQLAlchemyError, *DISCORD_ERRORS) as e :
			problems.append(str(e) if isinstance(e, RestoreError) else "I couldn't read the saved channels.")
	if not done :
		return
	text = "\n".join([f"♻️ **Staff mode:** what <@{key[1]}> deleted. {result.text}", *(f"❗ {why}" for why in problems)])
	view = None
	if snapshot is not None and (result.failed or problems) :
		from views.moderation.QuarantineAlert import alert_view  # its buttons use anti-nuke and the restore

		def view() :
			return alert_view(guild.id, None, snapshot.id)
	Alerts.send(guild, text, view)


async def _patiently(guild: discord.Guild, snapshot: Snapshot) -> Restored :
	"""Someone may have pressed a restore button already: that has to finish first."""
	for left in reversed(range(ROUNDS)) :
		try :
			return await ChannelRestore.restore(guild, snapshot)
		except RestoreError :
			if not left or ChannelRestore.refusal(guild) :
				raise
			await asyncio.sleep(SETTLE * 5)


def _snapshot(guild: discord.Guild, key: Sessions.Member, channel_ids: set[int]) -> tuple[Snapshot | None, int] :
	"""Only these channels, as they were when the staff mode started, and how many there is no copy of. A channel that was
	made later comes from the bot's memory."""
	rows = StaffModeTransactions().recent(*key, Sessions.now() - Settings.window(guild.id))
	snapshots = [found for row in reversed(rows) if row.snapshot_id
	             and (found := ServerSnapshots.read(guild, row.snapshot_id)) is not None]
	if not snapshots :
		return None, len(channel_ids)
	channels = {channel.id : Snapshots.describe(channel, True) for channel in ServerSnapshots.recently_deleted(guild)}
	for found in reversed(snapshots) :  # the newest one counts most
		channels |= found.channels
	channels = {channel_id : saved for channel_id, saved in channels.items() if channel_id in channel_ids}
	return replace(snapshots[0], channels=channels), len(channel_ids) - len(channels)
