"""Posts new items of a feed, and pauses feeds that can't be posted (section 10, item 10-1).

An item is marked as seen in the database right before it's sent, never after. So a restart, a second check that found
the same item, or an emptied queue can't post it twice; at worst, a crash in that split second loses one.

A post pings one role at most: the one staff chose for the feed. What the feed says is shown as plain text, and the
card's title is the only link in it.

When a channel is gone or closed to the bot, all its feeds pause and staff are told once: in the log of bot settings,
or without one by DM to whoever added the feed, or else to the server's owner.
"""
import logging
import re

import discord
from discord.utils import escape_mentions
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.feeds.Source import Item
from classes.feeds.sources import SOURCES
from classes.kernel.EmbedReplies import Preview
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.support.PermissionNotice import humanize_permission
from classes.templating import fit, render
from data.enums.Feeds import FeedPause
from database.database import Feeds
from database.transactions.FeedTransactions import FeedTransactions

PERMISSIONS = ["view_channel", "send_messages", "embed_links"]
# Placeholder -> what it stands for, for the help texts. context() fills in exactly these.
PLACEHOLDERS = {
	"title"        : "The title of the video, stream, post or article",
	"link"         : "Its link",
	"author"       : "Who made it",
	"server"       : "The server's name",
	"member_count" : "How many members the server has",
}
MAX_CARD_TITLE = 256  # Discord's limit, backslashes included
_FORMATTING = re.compile(r"([\\*_~`|>#\[\]()<:@-])")
_SCHEME = re.compile(r"https?://", re.IGNORECASE)


def plain(text: str) -> str :
	"""Text from a feed, so that Discord shows it as it is: no formatting, mentions, emojis or links. An address in it
	loses its https://, so it isn't a link of its own."""
	return _FORMATTING.sub(r"\\\1", _SCHEME.sub("", text))


def card_title(text: str) -> str :
	"""The title for the card's title field. Not for a [link](...) in a text: Discord shows the backslashes there."""
	title = plain(text)
	while len(title) > MAX_CARD_TITLE :
		text = text.removesuffix("…")[:-1] + "…"
		title = plain(text)
	return title


# == What a post looks like ==

def context(guild: discord.Guild, item: Item) -> dict :
	return {
		"title"        : plain(item.title),
		"link"         : item.link or "",
		"author"       : plain(item.author or ""),
		"server"       : lambda : escape_mentions(guild.name),
		"member_count" : lambda : guild.member_count or 0,
	}


def build(guild: discord.Guild, row: Feeds, item: Item) -> dict :
	"""The arguments for channel.send(). With {link} in the server's message, Discord makes its own preview of the page, so
	the bot leaves out its card, and the text isn't put in an embed."""
	role = guild.get_role(row.role_id) if row.role_id else None
	text = render(row.message, context(guild, item)).strip()
	content = fit(" ".join(part for part in (role and role.mention, text) if part))
	options = {"content" : content or None,
	           "allowed_mentions" : discord.AllowedMentions(everyone=False, users=False, replied_user=False,
	                                                        roles=[role] if role else False)}
	if item.link and "{link}" in (row.message or "") :
		return {**options, "content" : Preview(content)}
	embed = discord.Embed(title=card_title(item.title), url=item.link, colour=discord.Colour.blurple(), timestamp=item.time)
	if item.author :
		embed.set_author(name=item.author)
	if item.image :
		embed.set_image(url=item.image)
	source = SOURCES.get(row.source)
	embed.set_footer(text=f"{source.label} · {row.name}" if source else row.name)
	return {**options, "embed" : embed}


# == Posting ==

def problem(guild: discord.Guild, channel_id: int) -> tuple[FeedPause, str] | None :
	"""Why nothing can be posted in this channel, or None."""
	channel = guild.get_channel(channel_id)
	if channel is None :
		return FeedPause.NO_CHANNEL, "the channel was deleted. Pick another one with `/feed edit`."
	if missing := check_missing_channel_permissions(channel, PERMISSIONS) :
		needed = ", ".join(f"**{humanize_permission(permission)}**" for permission in missing)
		return FeedPause.NO_PERMISSION, (f"I'm missing {needed} in {channel.mention} (#{channel.name}). Give me that, then "
		                                 f"use `/feed edit` with `paused: False`.")
	return None


async def post_new(guild: discord.Guild, feed_id: int, items: list[Item]) -> None :
	"""The queued task: posts these items, in this order, unless they already were."""
	for item in items :
		row = FeedTransactions().get(feed_id)
		if row is None :
			return
		if stop := problem(guild, row.channel_id) :
			pause_channel(guild, row.channel_id, *stop)
			return
		if not FeedTransactions().claim(feed_id, item.id) :
			continue
		try :
			await guild.get_channel(row.channel_id).send(**build(guild, row, item))
		except (discord.Forbidden, discord.NotFound) :
			# The channel was closed or deleted a moment ago, or Discord sees something that the check above doesn't.
			pause_channel(guild, row.channel_id, *(problem(guild, row.channel_id) or (
				FeedPause.NO_PERMISSION, f"Discord doesn't let me post in <#{row.channel_id}>. Check my permissions there, then "
				                         f"use `/feed edit` with `paused: False`.")))
			return
		except discord.HTTPException as e :
			logging.warning(f"Feed {feed_id} in {guild.id}: Discord refused an item: {e.status} {e.code}")


# == Pausing ==

def pause_channel(guild: discord.Guild, channel_id: int, reason: FeedPause, why: str) -> None :
	"""Pauses every feed of a channel, and tells staff once."""
	_tell(guild, FeedTransactions().pause(reason, channel_id=channel_id), why)


def pause_failed(guild: discord.Guild, row: Feeds, times: int, error: str) -> None :
	_tell(guild, FeedTransactions().pause(FeedPause.FAILED, feed_id=row.id),
	      f"reading it failed {times} times in a row. The last time: {error} Check it with `/feed test`, then use "
	      f"`/feed edit` with `paused: False`, or remove it with `/feed remove`.")


def _tell(guild: discord.Guild, rows: list[Feeds], why: str) -> None :
	if not rows :
		return  # someone was told already
	logging.info(f"Feeds {[row.id for row in rows]} in {guild.id} are paused: {rows[0].paused}")
	names = ", ".join(f"**{plain(row.name)}**" for row in rows[:10]) + (f" and {len(rows) - 10} more" if len(rows) > 10 else "")
	text = f"⚠️ I paused {'this feed' if len(rows) == 1 else f'{len(rows)} feeds'}: {names}, because {why}"
	if not LogRouter.post(guild, LogCategory.BOT_SETTINGS, entries.feeds_paused(text)) :
		Queue().add(_tell_someone(guild, {row.created_by for row in rows}, text), priority=0)


async def _tell_someone(guild: discord.Guild, added_by: set[int | None], text: str) -> None :
	members = [guild.get_member(user_id) for user_id in added_by if user_id]
	for person in dict.fromkeys(member for member in (*members, guild.owner) if member is not None) :
		try :
			await person.send(f"{text}\n-# This is about the server {plain(guild.name)}.",
			                  allowed_mentions=discord.AllowedMentions.none())
			return
		except discord.HTTPException :
			continue  # their DMs are closed
	logging.info(f"Nobody in {guild.id} could be told about a paused feed")
