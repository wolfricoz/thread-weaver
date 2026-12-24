"""Channels made in a locked category while the lock is on. Part of Lockdown.py.

Discord gives a new channel a copy of its category's overrides: during a lock that's the locked state, which nobody saved.
Unlocking the category opens it only if it still looks exactly the same, because Discord passes a category's change on to
such channels. So locks look for these channels themselves:

	made = find(guild, LockdownTransactions().channels(guild.id))      # what each one looks like when it's open

A channel counts only if all of this is true, so that what staff set themselves is left alone:
- It was made after its category was locked, and nothing was saved for it.
- Every permission that the lock changed in the category is the same in the channel. One difference and it isn't a copy.

Only those permissions are put back, to what they were in the category. Whatever else staff changed in the new channel,
such as hiding it, stays. A channel that they hid from the bot as well is left alone.
"""
import json
from collections.abc import Container, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

import discord

from classes.permissions import Overrides, Templates
from classes.permissions.Overrides import ChannelOverrides, Override, Target
from database.database import LockdownSnapshots

# How far this computer's clock can be ahead of Discord's.
CLOCKS = timedelta(minutes=1)

# Per channel: what it looks like when it's open, and the reasons its category is locked for.
Copies = dict[int, tuple[ChannelOverrides, frozenset[str]]]


@dataclass(frozen=True)
class LockedCategory :
	"""What a lock did to a category: the permissions it changed, per role or member, as locked and as before."""
	id: int
	since: datetime
	reasons: frozenset[str]
	changed: dict[Target, tuple[int, Override, Override]]


def dump(overrides: ChannelOverrides) -> str :
	return json.dumps(Overrides.payload(overrides), separators=(",", ":"))


def load(text: str) -> ChannelOverrides :
	return {Target(item["type"], int(item["id"])) : Override(int(item["allow"]), int(item["deny"]))
	        for item in json.loads(text)}


def locked_categories(guild: discord.Guild, rows: Iterable[LockdownSnapshots]) -> list[LockedCategory] :
	"""The locked categories, compared with what was saved. Ask before unlocking: afterwards there is no difference."""
	saved: dict[int, list[LockdownSnapshots]] = {}
	for row in rows :
		if isinstance(guild.get_channel(row.channel_id), discord.CategoryChannel) :
			saved.setdefault(row.channel_id, []).append(row)
	found = []
	for category_id, mine in saved.items() :
		now, before, changed = Overrides.read(guild.get_channel(category_id)), load(mine[0].overwrites), {}
		for target in now | before :
			locked, was = now.get(target, Override()), before.get(target, Override())
			if touched := locked.changed(was) & (Templates.WRITE | Templates.TALK) :
				changed[target] = (touched, locked, was)
		if changed :
			found.append(LockedCategory(category_id, min(row.created_at for row in mine),
			                            frozenset(row.reason for row in mine), changed))
	return found


def opened(channel: discord.abc.GuildChannel, category: LockedCategory) -> ChannelOverrides | None :
	"""What the channel looks like when it's open, or None if it isn't a copy of its locked category."""
	if channel.created_at < category.since - CLOCKS :
		return None
	overrides = Overrides.read(channel)
	if not Overrides.held_with(channel.guild.me, overrides) & Templates.VIEW :
		return None
	for target, (touched, locked, was) in category.changed.items() :
		now = overrides.get(target, Override())
		if now.changed(locked) & touched :
			return None
		overrides[target] = Override(now.allow & ~touched | was.allow & touched, now.deny & ~touched | was.deny & touched)
	return {target : override for target, override in overrides.items() if override}


def copies(guild: discord.Guild, categories: Iterable[LockedCategory], known: Container[int]) -> Copies :
	"""The channels made in these categories since the lock. `known` are the channels that something is saved for."""
	found = {}
	for locked in categories :
		category = guild.get_channel(locked.id)
		for channel in category.channels if category else () :
			if channel.id not in known and (overrides := opened(channel, locked)) is not None :
				found[channel.id] = (overrides, locked.reasons)
	return found


def find(guild: discord.Guild, rows: list[LockdownSnapshots]) -> Copies :
	"""copies() of every locked category in the server. `rows` are all of the server's."""
	return copies(guild, locked_categories(guild, rows), {row.channel_id for row in rows})
