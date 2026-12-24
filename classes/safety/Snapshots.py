"""Channel snapshots (runbook items 11-5 and 14-1): what channels looked like at a moment, kept 7 days.

A snapshot holds, per channel or category: its name, type, category, position, permission overrides and (forums)
tags. It's read from the bot's cache, so taking one makes no Discord calls. Stored as compressed JSON in
channel_snapshots; RetentionPolicy removes it after 7 days.

The permission writer saves the channels it's about to change here, and undo reads them back. The daily snapshots,
/snapshot and restoring deleted channels (11-5) build on `take()` and `read()`.
"""
import json
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import discord

from classes.permissions import Overrides
from classes.permissions.Overrides import Override, Target
from database.transactions.SnapshotTransactions import SnapshotTransactions

DAILY = "daily"
ANTI_NUKE = "anti-nuke"
STAFF_MODE = "staff mode"
PERMISSION_CHANGE = "permission change"


@dataclass(frozen=True)
class Snapshot :
	"""A saved snapshot, read back. `channels` maps channel ids to what `describe` saved."""
	id: int
	server_id: int
	taken_at: datetime
	reason: str
	channels: dict[int, dict]

	def overrides(self, channel_id: int) -> Overrides.ChannelOverrides | None :
		"""The channel's overrides at that moment, or None if the channel isn't in this snapshot."""
		channel = self.channels.get(channel_id)
		if channel is None :
			return None
		return {Target(o["type"], int(o["id"])) : Override(int(o["allow"]), int(o["deny"]))
		        for o in channel["overrides"]}


def describe(channel: discord.abc.GuildChannel) -> dict :
	described = {"id" : channel.id, "name" : channel.name, "type" : channel.type.value,
	             "category" : channel.category_id, "position" : channel.position,
	             "overrides" : Overrides.payload(Overrides.read(channel))}
	if isinstance(channel, discord.ForumChannel) :
		described["tags"] = [tag.to_dict() | {"id" : tag.id} for tag in channel.available_tags]
	return described


def take(guild: discord.Guild, channels: Iterable[discord.abc.GuildChannel], reason: str) -> int :
	"""Saves these channels as they are now and returns the snapshot's id. Raises CommitError if it wasn't saved."""
	data = json.dumps({"channels" : [describe(channel) for channel in channels]}, separators=(",", ":"))
	return SnapshotTransactions().add(guild.id, reason, zlib.compress(data.encode("utf-8")))


def read(server_id: int, snapshot_id: int) -> Snapshot | None :
	"""The snapshot, or None if it's gone or belongs to another server."""
	row = SnapshotTransactions().get(server_id, snapshot_id)
	if row is None :
		return None
	channels = json.loads(zlib.decompress(row.data))["channels"]
	return Snapshot(row.id, row.server_id, row.taken_at, row.reason, {channel["id"] : channel for channel in channels})
