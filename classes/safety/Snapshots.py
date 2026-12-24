"""Channel snapshots (runbook items 11-5 and 14-1): what channels looked like at a moment, kept 7 days.

A snapshot holds, per channel or category: its name, type, category, position, permission overrides and (forums)
tags. It's read from the bot's cache, so taking one makes no Discord calls. Stored as compressed JSON in
channel_snapshots; RetentionPolicy removes it after 7 days.

The permission writer saves the channels it's about to change here with `take()`, and undo reads them back. The snapshots
of a whole server, to restore deleted channels (11-5), are in ServerSnapshots.py. They also have the channels' other
settings, such as the topic, slow mode and whether a channel is age-restricted.
"""
import json
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import discord

from classes.permissions import Overrides
from classes.permissions.Overrides import Override, Target
from database.database import ChannelSnapshots
from database.transactions.SnapshotTransactions import SnapshotTransactions

DAILY = "daily"
ANTI_NUKE = "anti-nuke"
STAFF_MODE = "staff mode"
PERMISSION_CHANGE = "permission change"

# Discord's name for a setting -> discord.py's.
SETTINGS = {
	"topic"                              : "topic",
	"nsfw"                               : "nsfw",
	"rate_limit_per_user"                : "slowmode_delay",
	"bitrate"                            : "bitrate",
	"user_limit"                         : "user_limit",
	"rtc_region"                         : "rtc_region",
	"video_quality_mode"                 : "video_quality_mode",
	"default_auto_archive_duration"      : "default_auto_archive_duration",
	"default_thread_rate_limit_per_user" : "default_thread_slowmode_delay",
	"default_sort_order"                 : "default_sort_order",
	"default_forum_layout"               : "default_layout",
}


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


def describe(channel: discord.abc.GuildChannel, full: bool = False) -> dict :
	"""`full` adds the settings that are needed to make the channel again."""
	described = {"id" : channel.id, "name" : channel.name, "type" : channel.type.value,
	             "category" : channel.category_id, "position" : channel.position,
	             "overrides" : Overrides.payload(Overrides.read(channel))}
	if isinstance(channel, discord.ForumChannel) :
		described["tags"] = [tag.to_dict() | {"id" : tag.id} for tag in channel.available_tags]
		if full and channel.flags.require_tag :
			described["require_tag"] = True
	if full and (settings := _settings(channel)) :
		described["settings"] = settings
	return described


def _settings(channel: discord.abc.GuildChannel) -> dict :
	"""The settings that aren't Discord's default, under the names Discord's API has for them."""

	def value(name: str) :
		found = getattr(channel, name, None)
		return getattr(found, "value", found)

	found = {key : value(name) for key, name in SETTINGS.items()}
	if emoji := getattr(channel, "default_reaction_emoji", None) :
		found["default_reaction_emoji"] = {"emoji_id" : emoji.id, "emoji_name" : None if emoji.id else emoji.name}
	if channel.type == discord.ChannelType.category :
		found = {"nsfw" : found["nsfw"]}
	return {key : setting for key, setting in found.items() if setting}


def take(guild: discord.Guild, channels: Iterable[discord.abc.GuildChannel], reason: str) -> int :
	"""Saves these channels as they are now and returns the snapshot's id. Raises CommitError if it wasn't saved."""
	return save(guild.id, [describe(channel) for channel in channels], reason)


def save(server_id: int, described: list[dict], reason: str) -> int :
	data = json.dumps({"channels" : described}, separators=(",", ":"))
	return SnapshotTransactions().add(server_id, reason, zlib.compress(data.encode("utf-8")))


def read(server_id: int, snapshot_id: int) -> Snapshot | None :
	"""The snapshot, or None if it's gone or belongs to another server."""
	row = SnapshotTransactions().get(server_id, snapshot_id)
	return None if row is None else unpack(row)


def unpack(row: ChannelSnapshots) -> Snapshot :
	channels = json.loads(zlib.decompress(row.data))["channels"]
	return Snapshot(row.id, row.server_id, row.taken_at, row.reason, {channel["id"] : channel for channel in channels})
