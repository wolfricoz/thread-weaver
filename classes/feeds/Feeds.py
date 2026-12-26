"""Adding and changing a server's feeds (section 10, item 10-4). modules/Feeds.py has the commands, classes/feeds/Poller.py
does the checking.

Everything here raises Refused, whose text is for whoever asked. A feed is read once before it's saved, and what is there
then counts as seen: a feed that can't be read is never saved, and nothing old is posted.
"""
import json
import logging

import discord
from discord import app_commands

from classes.automation.common import Refused
from classes.feeds import Poller, Posting
from classes.feeds.SafeFetch import FetchError
from classes.feeds.Source import Found, Item, Wanted
from classes.feeds.sources import SOURCES
from classes.kernel.StaffScopes import MANAGE_FEEDS, has_scope
from classes.support.Refusals import need
from data.enums.Feeds import FeedPause
from database.database import Feeds
from database.transactions.FeedTransactions import FeedTransactions

MAX_MESSAGE = 1000
# Reads that staff can start, per server: 6 a minute.
READS, PER = 6, 60.0
_reads: dict[int, app_commands.Cooldown] = {}


def reset() -> None :
	"""Forgets who read what lately. For tests."""
	_reads.clear()


def find(guild_id: int, chosen: str) -> Feeds :
	"""The feed that someone picked from the list."""
	row = FeedTransactions().get(int(chosen)) if chosen.isascii() and chosen.isdecimal() and len(chosen) < 19 else None
	if row is None or row.server_id != guild_id :
		raise Refused("There's no feed like that. Pick one from the list Discord suggests.")
	return row


def check_feed(by: discord.Member, row: Feeds, here=None) -> None :
	"""Refuses unless the member may change feeds in the channel this one posts in. `here` counts if that was deleted."""
	channel = by.guild.get_channel(row.channel_id) or here
	if not has_scope(by, MANAGE_FEEDS, channel) :
		raise Refused(f"You can't change feeds in {getattr(channel, 'mention', f'<#{row.channel_id}>')}.")


def check_channel(by: discord.Member, channel: discord.TextChannel) -> None :
	"""Refuses a channel where the member may not set up feeds, or where the bot can't post them."""
	if not has_scope(by, MANAGE_FEEDS, channel) :
		raise Refused(f"You can't set up feeds in {channel.mention}.")
	need(channel, Posting.PERMISSIONS, "post new items of a feed")


def check_role(by: discord.Member, channel: discord.TextChannel, role: discord.Role) -> None :
	"""A feed can't ping a role that whoever sets it up couldn't ping there themselves."""
	if role.is_default() :
		raise Refused("A feed can't ping @everyone. Pick a role that members choose to have.")
	if not role.mentionable and not channel.permissions_for(by).mention_everyone :
		raise Refused(f"You can't mention {role.mention} in {channel.mention} yourself, so a feed can't do it for you. "
		              f"Allow everyone to mention the role, or ask someone with the Mention Everyone permission.")


def ping_warning(channel: discord.TextChannel, role: discord.Role | None) -> str :
	"""Discord shows a mention the bot may not make, but pings nobody and says nothing."""
	if role is None or role.mentionable or channel.permissions_for(channel.guild.me).mention_everyone :
		return ""
	return (f"\n⚠️ Nobody gets a ping yet: allow everyone to mention {role.mention}, or give me the Mention Everyone "
	        f"permission in {channel.mention}.")


async def add(by: discord.Member, source_name: str, link: str, channel: discord.TextChannel, role: discord.Role | None,
              message: str | None) -> Feeds :
	server_id = by.guild.id
	source = SOURCES[source_name]
	_check_room(server_id)
	if role is not None :
		check_role(by, channel, role)
	found: Found = await _read(server_id, source_name, source.resolve(link))
	_check_room(server_id)  # someone else can have added one in the meantime
	for row in FeedTransactions().for_server(server_id) :
		if (row.source, row.address, row.channel_id) == (source_name, found.address, channel.id) :
			raise Refused(f"**{Posting.plain(row.name)}** is already posted in {channel.mention}.")
	feed_id = FeedTransactions().add(
		server_id=server_id, channel_id=channel.id, source=source_name, name=found.name, address=found.address,
		role_id=role.id if role else None, message=message, created_by=by.id, etag=found.batch.etag,
		last_modified=found.batch.last_modified, checked_at=discord.utils.utcnow(),
		recent_items=json.dumps([item.id for item in found.batch.items[:Poller.WINDOW]]))
	return FeedTransactions().get(feed_id)


def _check_room(server_id: int) -> None :
	most = Poller.limit(server_id)
	if FeedTransactions().count(server_id) >= most :
		raise Refused(f"This server has {most} feeds, which is the most it can have. " + (
			"Remove one first with `/feed remove`." if most == Poller.PREMIUM_FEEDS else
			f"Remove one first with `/feed remove`. Premium servers can have {Poller.PREMIUM_FEEDS}."))


async def newest(row: Feeds) -> Item | None :
	"""What is at the top of a feed now."""
	source = SOURCES[row.source]
	batch = (await _read(row.server_id, row.source, source.read([Wanted(row.address)])))[row.address]
	return batch.items[0] if batch and batch.items else None


async def _read(server_id: int, source_name: str, reading) :
	"""Waits for a source, and turns whatever goes wrong into an answer for staff."""
	try :
		if problem := SOURCES[source_name].problem() :
			raise Refused(problem)
		if _reads.setdefault(server_id, app_commands.Cooldown(READS, PER)).update_rate_limit() :
			raise Refused("That's a lot of feeds at once. Try again in a minute.")
	except Refused :
		reading.close()
		raise
	try :
		return await reading
	except FetchError as error :
		raise Refused(str(error)) from None
	except Exception as error :
		logging.error(f"Reading a {source_name} feed for {server_id} failed: {type(error).__name__}", exc_info=True)
		raise Refused("Something in it is more than I can read.") from None


def change(by: discord.Member, row: Feeds, channel: discord.TextChannel | None = None, role: discord.Role | None = None,
           message: str | None = None, paused: bool | None = None, clear: str | None = None) -> Feeds :
	"""Changes what is given and keeps the rest. `clear` is "role" or "message"."""
	guild = by.guild
	values = {name : value for name, value in {
		"channel_id" : channel and channel.id, "role_id" : role and role.id, "message" : message}.items() if value is not None}
	if clear is not None :
		values[{"role" : "role_id", "message" : "message"}[clear]] = None
	place = channel or guild.get_channel(row.channel_id)
	pinged = role or (guild.get_role(row.role_id) if row.role_id and clear != "role" else None)
	if pinged is not None and place is not None and (role is not None or channel is not None) :
		check_role(by, place, pinged)
	# A new channel solves what was wrong with the old one.
	resumes = paused is False or channel is not None and paused is None and row.paused in (
		FeedPause.NO_CHANNEL, FeedPause.NO_PERMISSION)
	if paused :
		values["paused"] = row.paused or FeedPause.STAFF
	elif resumes :
		if stop := Posting.problem(guild, values.get("channel_id", row.channel_id)) :
			raise Refused(f"This feed can't go on yet: {stop[1]}")
		values.update(paused=None, failures=0)
	if not values :
		raise Refused("Pick something to change.")
	if not FeedTransactions().update(row.id, **values) :
		raise Refused("This feed was removed.")
	return FeedTransactions().get(row.id)


def what_changed(before: Feeds, after: Feeds) -> str :
	"""For the log of setting changes."""
	return "changed" if after.paused == before.paused else "paused" if after.paused else "goes on"


def describe(guild: discord.Guild, row: Feeds, waits: bool) -> str :
	"""One line about a feed, for /feed list."""
	source = SOURCES.get(row.source)
	role = f", pings <@&{row.role_id}>" if row.role_id else ""
	if row.paused :
		state = FeedPause(row.paused).label
	elif source is None or source.problem() :
		state = source.problem().rstrip(".") if source else "I can't read this kind of feed any more"
	elif waits :
		state = "waits: this server has more feeds than it can have without premium"
	elif row.failures :
		state = f"the last {row.failures} checks failed" if row.failures > 1 else "the last check failed"
	else :
		state = f"checked {discord.utils.format_dt(row.checked_at, 'R')}" if row.checked_at else "not checked yet"
	return f"- **{source.label if source else row.source}: {Posting.plain(row.name)}** in <#{row.channel_id}>{role} ({state})"
