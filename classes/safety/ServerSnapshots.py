"""Snapshots of all of a server's channels, to bring deleted ones back (runbook item 11-5).

	ServerSnapshots.before_acting(guild, Snapshots.STAFF_MODE)     # the snapshot's ID, or None. Never raises, no waiting
	ServerSnapshots.deleted(guild, snapshot)                       # what was in it and is gone now
	await ChannelRestore.restore(guild, snapshot, run_by)          # classes/safety/ChannelRestore.py

They are taken once a day (tasks/SnapshotTask.py), when anti-nuke responds, and by staff mode (section 17). Everything
comes from the bot's memory, so there are no calls to Discord. Kept 7 days, with the permission writer's own snapshots
(Snapshots.PERMISSION_CHANGE), which only have the channels of one change and aren't offered here.

- What is saved for a locked channel (panic mode, a raid, a lock) is how it looks when it's open. A channel that comes
  back would otherwise stay locked for good.
- When anti-nuke steps in, the first channels are gone already. So what was deleted in the last 10 minutes is remembered,
  and is part of its snapshot. When a category is deleted, its channels stay without one: that is remembered as well.
- A restored channel is a new one to Discord. restored_channels says which one it was, so nothing comes back twice.
"""
import logging
import time
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Modules
from classes.permissions import Overrides
from classes.safety import Lockdown, Snapshots
from classes.safety.Snapshots import ANTI_NUKE, DAILY, STAFF_MODE, Snapshot
from database.exceptions.CommitError import CommitError
from database.transactions.RestoredChannelTransactions import RestoredChannelTransactions
from database.transactions.SnapshotTransactions import SnapshotTransactions

LABELS = {DAILY : "daily", ANTI_NUKE : "anti-nuke", STAFF_MODE : "staff mode"}
# How long a deleted channel is remembered, in seconds: as long as anti-nuke counts.
REMEMBER = 600
MOST_REMEMBERED = 500
# During an attack anti-nuke can respond many times: one snapshot is enough while the channels are the same.
REUSE = 60
EVERY = timedelta(days=1)

# server -> channel ID -> when, and what it was. For a channel that lost its category: the category's ID.
_gone: dict[int, dict[int, tuple[float, discord.abc.GuildChannel]]] = {}
_moved: dict[int, dict[int, tuple[float, int]]] = {}
_latest: dict[int, tuple[float, frozenset[int], int]] = {}
# A channel the bot just made isn't in its memory until Discord tells about it: ID -> until when to believe it's there.
_fresh: dict[int, float] = {}


# == Remembering what is deleted ==

def note_deleted(channel: discord.abc.GuildChannel) -> None :
	_fresh.pop(channel.id, None)
	if Modules.is_enabled(channel.guild.id, Modules.SAFETY) :
		_note(_gone, channel.guild.id, channel.id, channel)


def note_moved(before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) -> None :
	"""A channel that has no category any more: it was moved out, or the category is deleted."""
	if before.category_id and after.category_id is None and Modules.is_enabled(after.guild.id, Modules.SAFETY) :
		_note(_moved, after.guild.id, after.id, before.category_id)


def _note(store: dict, guild_id: int, channel_id: int, value) -> None :
	now = time.monotonic()
	for other in list(store) :
		store[other] = {key : item for key, item in store[other].items() if item[0] > now - REMEMBER}
		if not store[other] :
			del store[other]
	mine = store.setdefault(guild_id, {})
	mine[channel_id] = now, value
	while len(mine) > MOST_REMEMBERED :
		del mine[next(iter(mine))]


def _recent(store: dict, guild_id: int) -> dict :
	now = time.monotonic()
	return {key : value for key, (when, value) in store.get(guild_id, {}).items() if when > now - REMEMBER}


def recently_deleted(guild: discord.Guild) -> list[discord.abc.GuildChannel] :
	return [channel for channel in _recent(_gone, guild.id).values() if guild.get_channel(channel.id) is None]


def reset() -> None :
	"""Forgets everything. For tests."""
	for store in (_gone, _moved, _latest, _fresh) :
		store.clear()


# == Taking ==

def take(guild: discord.Guild, reason: str) -> int :
	"""Saves every channel as it is when it's open, and returns the snapshot's ID. Raises CommitError or SQLAlchemyError."""
	lost = recently_deleted(guild) if reason == ANTI_NUKE else []
	channels = [*guild.channels, *lost]
	described = [Snapshots.describe(channel, True) for channel in channels]
	unlocked = Lockdown.open_state(guild, lost)
	if reason == ANTI_NUKE :
		moved = _recent(_moved, guild.id)
		for item in described :
			category_id = moved.get(item["id"])
			if item["category"] is None and category_id and guild.get_channel(category_id) is None :
				item["category"] = category_id
	for item in described :
		if item["id"] in unlocked :
			item["overrides"] = Overrides.payload(unlocked[item["id"]])
	return Snapshots.save(guild.id, described, reason)


def before_acting(guild: discord.Guild, reason: str) -> int | None :
	"""Takes a snapshot for anti-nuke or staff mode. Never raises: protecting the server goes on without one."""
	if guild.unavailable :
		return None
	now, there = time.monotonic(), frozenset(channel.id for channel in guild.channels)
	if reason == ANTI_NUKE and guild.id in _latest :
		when, channels, snapshot_id = _latest[guild.id]
		if now - when < REUSE and channels == there :
			return snapshot_id
	try :
		snapshot_id = take(guild, reason)
	except (CommitError, SQLAlchemyError) as e :
		logging.error(f"Snapshots: the channels of {guild.id} couldn't be saved ({reason}): {type(e).__name__}")
		return None
	except Exception as e :
		logging.error(f"Snapshots: the channels of {guild.id} couldn't be read ({reason}): {type(e).__name__}", exc_info=True)
		return None
	if reason == ANTI_NUKE :
		_latest[guild.id] = now, there, snapshot_id
	return snapshot_id


def due(guilds: Iterable[discord.Guild], now: datetime | None = None) -> list[discord.Guild] :
	"""The servers whose daily snapshot has to be taken. Each has its own time of day, which follows from its ID."""
	now = now or datetime.now(timezone.utc)
	last = SnapshotTransactions().last_taken(DAILY)
	midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
	found = []
	for guild in guilds :
		if guild.unavailable or not guild.channels or not Modules.is_enabled(guild.id, Modules.SAFETY) :
			continue
		turn = midnight + timedelta(minutes=(guild.id >> 22) % 1440)
		if turn > now :
			turn -= EVERY
		if guild.id not in last or last[guild.id] < turn :
			found.append(guild)
	return found


# == Looking ==

def read(guild: discord.Guild, snapshot_id: int) -> Snapshot | None :
	"""The snapshot, or None if it's gone, another server's, or only of a permission change."""
	found = Snapshots.read(guild.id, snapshot_id)
	return found if found and found.reason in LABELS else None


def for_server(guild: discord.Guild) -> list[Snapshot] :
	"""The server's snapshots, newest first."""
	return [Snapshots.unpack(row) for row in SnapshotTransactions().for_server(guild.id, list(LABELS))]


def deleted(guild: discord.Guild, snapshot: Snapshot, restored: dict[int, int | None] | None = None) -> list[dict] :
	"""What was in the snapshot and is gone now: categories first, then in Discord's order. What was restored since is
	there again, under its new ID. `restored` saves reading that again for every snapshot of a list."""
	restored = RestoredChannelTransactions().for_server(guild.id) if restored is None else restored
	gone = [item for item in snapshot.channels.values() if now_at(guild, item["id"], restored) is None]
	return sorted(gone, key=lambda item : (item["type"] != discord.ChannelType.category.value, item["position"], item["id"]))


def now_at(guild: discord.Guild, channel_id: int, restored: dict[int, int | None]) -> int | None :
	"""The ID of the channel, or of what it was restored as. None if neither exists."""
	seen = set()
	while channel_id and channel_id not in seen :
		if guild.get_channel(channel_id) is not None or is_fresh(channel_id) :
			return channel_id
		seen.add(channel_id)
		channel_id = restored.get(channel_id)
	return None


def made(channel_id: int, seconds: float = 60) -> None :
	"""ChannelRestore just made this channel."""
	now = time.monotonic()
	for other in [other for other, until in _fresh.items() if until < now] :
		del _fresh[other]
	_fresh[channel_id] = now + seconds


def is_fresh(channel_id: int) -> bool :
	return _fresh.get(channel_id, 0) > time.monotonic()
