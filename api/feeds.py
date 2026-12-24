"""Feeds for the dashboard (runbook item 11-3): what `/feed` does, through classes/feeds/Feeds.py.

The answers never have a feed's address, because a private feed's address can hold a key. Adding one reads it first, so
that request can take a few seconds.
"""
from enum import StrEnum
from typing import Annotated

import discord
from pydantic import Field, StrictBool

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, log, not_found, readable, role_of, setup_router, text_id
from classes.feeds import Feeds, Poller, Posting
from classes.feeds.sources import SOURCES
from classes.kernel.Modules import FEEDS
from classes.kernel.StaffScopes import MANAGE_FEEDS
from database.database import Feeds as Row
from database.transactions.FeedTransactions import FeedTransactions

router = setup_router()

SourceName = StrEnum("SourceName", {name.upper() : name for name in SOURCES})
Message = Annotated[str, Field(min_length=1, max_length=Feeds.MAX_MESSAGE)]


class NewFeed(Body) :
	"""A new feed: its source, its link or handle, and where new items are posted."""
	source: SourceName
	link: Annotated[str, Field(min_length=1, max_length=2000)]
	channel_id: Id
	role_id: Id | None = None
	message: Message | None = None


class FeedChanges(Body) :
	"""What to change; anything left out stays. A role or message of null: none."""
	channel_id: Id | None = None
	role_id: Id | None = None
	message: Message | None = None
	paused: StrictBool | None = None


def as_data(row: Row, waiting: set[int]) -> dict :
	return {"id"         : str(row.id), "source" : row.source, "name" : row.name, "channel_id" : str(row.channel_id),
	        "role_id"    : text_id(row.role_id), "message" : row.message, "paused" : row.paused, "failures" : row.failures,
	        "waiting"    : row.id in waiting,  # over the limit of a server without premium
	        "checked_at" : row.checked_at.isoformat() if row.checked_at else None}


def one(by: discord.Member, row: Row) -> dict :
	"""One feed. `warning` says why nobody gets a ping, if the bot can't mention the role."""
	channel, role = by.guild.get_channel(row.channel_id), by.guild.get_role(row.role_id or 0)
	warning = Feeds.ping_warning(channel, role) if channel else ""
	waiting = Poller.over_limit(by.guild.id, FeedTransactions().for_server(by.guild.id))
	return as_data(row, waiting) | {"warning" : readable(by.guild, warning.replace("⚠️", "").strip())}


def note(by: discord.Member, row: Row, change: str | None) -> None :
	log(by, f"feed {row.name}", change)


def require_feed(by: discord.Member, feedid: int) -> Row :
	"""The server's own feed, in a channel where this member may change it."""
	row = FeedTransactions().get(feedid) if feedid <= MAX_ID else None
	if row is None or row.server_id != by.guild.id :
		raise not_found("Feed")
	Feeds.check_feed(by, row)
	return row


@router.get("/feeds/{guildid}")
async def list_feeds(guildid: int, by: discord.Member = asks(FEEDS, scope=MANAGE_FEEDS)) :
	"""The feeds and how they are doing, and what can be followed."""
	rows = FeedTransactions().for_server(guildid)
	waiting = Poller.over_limit(guildid, rows)
	return {
		"feeds"        : [as_data(row, waiting) for row in rows],
		"sources"      : [{"source" : name, "label" : source.label, "hint" : source.hint, "problem" : source.problem()}
		                  for name, source in SOURCES.items()],
		"placeholders" : Posting.PLACEHOLDERS,
		"limits"       : {"feeds" : Poller.limit(guildid), "message" : Feeds.MAX_MESSAGE,
		                  "check_seconds" : int(Poller.every(guildid).total_seconds())},
	}


@router.post("/feeds/{guildid}", status_code=201)
async def add_feed(guildid: int, new: NewFeed, by: discord.Member = asks(FEEDS, scope=MANAGE_FEEDS)) :
	"""Follows a feed. What is there already isn't posted. The role must be one this member can mention there."""
	channel, role = channel_of(by.guild, new.channel_id), role_of(by.guild, new.role_id)
	Feeds.check_channel(by, channel)
	row = await Feeds.add(by, new.source.value, new.link, channel, role, new.message)
	note(by, row, f"added, posts in {channel.mention}")
	return one(by, row)


@router.put("/feeds/{guildid}/{feedid}")
async def change_feed(guildid: int, feedid: int, changes: FeedChanges, by: discord.Member = asks(FEEDS, scope=MANAGE_FEEDS)) :
	"""Changes where or how a feed is posted, or pauses it."""
	before, given = require_feed(by, feedid), changes.given()
	channel, role = channel_of(by.guild, changes.channel_id), role_of(by.guild, changes.role_id)
	if channel is not None :
		Feeds.check_channel(by, channel)
	clear = [name for name, column in (("role", "role_id"), ("message", "message")) if column in given and given[column] is None]
	row = Feeds.change(by, before, channel, role, changes.message, changes.paused, clear[0] if clear else None)
	if len(clear) > 1 :
		row = Feeds.change(by, row, clear=clear[1])
	note(by, row, Feeds.what_changed(before, row))
	return one(by, row)


@router.delete("/feeds/{guildid}/{feedid}")
async def remove_feed(guildid: int, feedid: int, by: discord.Member = asks(FEEDS, scope=MANAGE_FEEDS)) :
	"""Stops following a feed. What was posted stays."""
	row = require_feed(by, feedid)
	FeedTransactions().remove(row.id)
	note(by, row, None)
	return {"message" : f"Feed {row.name} removed"}
