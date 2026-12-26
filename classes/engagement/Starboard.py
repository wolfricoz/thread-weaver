"""The starboard: messages with enough stars are copied to one channel (section 08, runbook item 08-3).

A message that reaches the number of stars is posted there once. The count and the text are kept up to date, and the
copy goes when the message drops below the number or is deleted. The first message of a forum post is shown as the whole
post: title, tags, opening message and number of replies.

What never gets there:
- the author's own star doesn't count;
- nothing from an age-restricted channel, unless the starboard is age-restricted too;
- nothing from a channel that some people who see the starboard can't see, and nothing from private threads. This is
  judged per role, so a server that hides everything from @everyone until a member is verified works as expected.
These are asked again on every change, so a copy also goes when its channel gets hidden later.

A copy is another member's message: it pings nobody, and the database only has IDs. Deleting the message, its thread or
its channel deletes the copy, also while the module is off. If Discord refuses that, a timed action tries again.

Everything runs one by one in the queue, so two stars at the same moment can't post a message twice. If staff delete a
copy by hand, it stays away.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel import Modules, Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.kernel.EmbedReplies import text_of
from classes.kernel.Queue import Queue
from classes.support.PermissionNotice import PermissionNotice
from database.database import StarboardEntries
from database.transactions.StarboardTransactions import StarboardTransactions
from resources.configs.ConfigMapping import ConfigMapping

DEFAULT_STARS, MAX_STARS = 3, 1000
DEFAULT_EMOJI = "⭐"
# What the bot needs in the starboard channel.
PERMISSIONS = ["view_channel", "send_messages", "embed_links", "read_message_history"]
GOLD = discord.Colour(0xFFAC33)
SILENT = discord.AllowedMentions.none()

REMOVE_KIND = "starboard_remove"
# When a copy can't be deleted, the bot tries again every hour, for a week at most.
RETRY, MAX_TRIES = timedelta(hours=1), 168

# Servers with something on a starboard: only their edited and deleted messages are looked up. None until first used.
_servers: set[int] | None = None
# Updates that wait in the queue, by message: many stars at once need only one.
_waiting: dict[int, object] = {}


@dataclass(frozen=True)
class Settings :
	"""A server's starboard."""
	channel_id: int
	stars: int
	emoji: str


def settings(guild_id: int) -> Settings | None :
	"""None if the server has no starboard, or the module is off."""
	return stored(guild_id) if Modules.is_enabled(guild_id, Modules.ENGAGEMENT) else None


def stored(guild_id: int) -> Settings | None :
	"""What staff set up, also while the module is off."""
	config = ConfigData().get_guild(guild_id)
	channel_id = str(config.get(ConfigMapping.STARBOARD_CHANNEL) or "")
	if not channel_id.isdecimal() :
		return None
	stars = str(config.get(ConfigMapping.STARBOARD_THRESHOLD) or "")
	return Settings(int(channel_id), max(1, int(stars)) if stars.isdecimal() else DEFAULT_STARS,
	                str(config.get(ConfigMapping.STARBOARD_EMOJI) or DEFAULT_EMOJI))


def is_star(emoji: discord.PartialEmoji | discord.Emoji | str, wanted: str) -> bool :
	"""Whether a reaction is the server's star. Its own emojis go by ID, because they can be renamed."""
	star = discord.PartialEmoji.from_str(wanted)
	emoji = discord.PartialEmoji.from_str(emoji) if isinstance(emoji, str) else emoji
	if star.id or emoji.id :
		return star.id == emoji.id
	return star.name.replace("\ufe0f", "") == emoji.name.replace("\ufe0f", "")


def forget() -> None :
	"""Reads from the database again which servers have a starboard. For tests."""
	global _servers
	_servers = None
	_waiting.clear()


def _in_use(guild_id: int) -> bool :
	global _servers
	if _servers is None :
		_servers = StarboardTransactions().servers()
	return guild_id in _servers


# == What happened ==

def on_reaction(guild: discord.Guild, channel_id: int, message_id: int, emoji: discord.PartialEmoji | None) -> None :
	"""A reaction was added or removed. No emoji: all of them were removed."""
	wanted = settings(guild.id)
	if wanted is not None and (emoji is None or is_star(emoji, wanted.emoji)) :
		_queue_update(guild, wanted, channel_id, message_id)


def on_edited(guild: discord.Guild, channel_id: int, message_id: int) -> None :
	wanted = settings(guild.id)
	if wanted is not None and _in_use(guild.id) and StarboardTransactions().get(message_id) is not None :
		_queue_update(guild, wanted, channel_id, message_id)


def _queue_update(guild: discord.Guild, wanted: Settings, channel_id: int, message_id: int) -> None :
	# Looked up in the queue instead of only remembered: /restart_queue can empty it.
	if channel_id == wanted.channel_id or _waiting.get(message_id) in Queue().normal_priority_queue :
		return
	_waiting[message_id] = update(guild, channel_id, message_id)
	Queue().add(_waiting[message_id])


def on_deleted(guild: discord.Guild, message_ids: set[int]) -> None :
	if _in_use(guild.id) :
		_remove_all(guild, StarboardTransactions().of_messages(message_ids))


def on_channel_deleted(guild: discord.Guild, channel_id: int) -> None :
	"""A channel, forum or thread is gone."""
	if _in_use(guild.id) :
		StarboardTransactions().delete_board(channel_id)
		_remove_all(guild, StarboardTransactions().in_channel(channel_id))


def _remove_all(guild: discord.Guild, entries: list[StarboardEntries]) -> None :
	for entry in entries :
		Queue().add(remove(guild, entry.message_id))


# == Keeping the copy right ==

async def update(guild: discord.Guild, channel_id: int, message_id: int) -> None :
	"""Posts, changes or removes the copy, whatever fits the message as it is now."""
	_waiting.pop(message_id, None)
	wanted, entry = settings(guild.id), StarboardTransactions().get(message_id)
	source = guild.get_channel_or_thread(channel_id)
	if wanted is None :
		return
	try :
		if source is None :  # an archived thread isn't in discord.py's memory
			source = await guild.fetch_channel(channel_id)
		message = await source.fetch_message(message_id)
	except discord.NotFound :
		await remove(guild, message_id)
		return
	except discord.Forbidden :
		await PermissionNotice.notify(guild, channel=source, missing=["view_channel", "read_message_history"],
		                              purpose="copy messages with stars to the starboard")
		return
	board = guild.get_channel(entry.starboard_channel_id if entry else wanted.channel_id)
	if board is None or message.is_system() :
		return
	stars = await count_stars(message, wanted)
	if stars < wanted.stars or not may_show(source, board) :
		if entry :
			await remove(guild, message_id)
		return
	content, embed = build(message, source, wanted.emoji, stars)
	try :
		if entry is None :
			await _post(message, source, board, stars, content, embed)
			return
		await board.get_partial_message(entry.starboard_message_id).edit(content=content, embed=embed, allowed_mentions=SILENT)
	except discord.NotFound :
		pass  # staff deleted the copy: it stays away
	except discord.Forbidden :
		await PermissionNotice.notify(guild, channel=board, missing=PERMISSIONS, purpose="fill the starboard")
		return
	StarboardTransactions().set_stars(message_id, stars)


async def _post(message: discord.Message, source, board: discord.TextChannel, stars: int, content: str,
                embed: discord.Embed) -> None :
	link = discord.ui.View()
	link.add_item(discord.ui.Button(label="Open the original", url=message.jump_url))
	copy = await board.send(content, embed=embed, view=link, allowed_mentions=SILENT)
	try :
		StarboardTransactions().add(
			message_id=message.id, server_id=board.guild.id, channel_id=source.id, author_id=message.author.id,
			parent_id=source.parent_id if isinstance(source, discord.Thread) else None, starboard_channel_id=board.id,
			starboard_message_id=copy.id, stars=stars)
	except Exception :
		await copy.delete()  # nobody would ever update or remove it
		raise
	_in_use(board.guild.id)
	_servers.add(board.guild.id)


async def count_stars(message: discord.Message, wanted: Settings) -> int :
	"""The stars on a message, without the author's own."""
	reaction = discord.utils.find(lambda r : is_star(r.emoji, wanted.emoji), message.reactions)
	if reaction is None :
		return 0
	if reaction.count < wanted.stars :  # too few either way, so Discord doesn't have to be asked
		return reaction.count
	kinds = [discord.ReactionType.normal] + ([discord.ReactionType.burst] if reaction.burst_count else [])
	own = 0
	for kind in kinds :
		# Discord lists who reacted by ID, so the author comes first after the ID just below theirs.
		async for user in reaction.users(limit=1, after=discord.Object(message.author.id - 1), type=kind) :
			own += user.id == message.author.id
	return reaction.count - own


def may_show(source, board: discord.TextChannel) -> bool :
	"""Whether everyone who sees the starboard may read this channel. See the top of this file."""
	place = source.parent if isinstance(source, discord.Thread) else source
	if place is None or isinstance(source, discord.Thread) and source.is_private() :
		return False
	if place.is_nsfw() and not board.is_nsfw() :
		return False
	return not any(board.permissions_for(role).view_channel and not place.permissions_for(role).view_channel
	               for role in board.guild.roles if not role.is_bot_managed())


# == What a copy looks like ==

def build(message: discord.Message, source, emoji: str, stars: int) -> tuple[str, discord.Embed] :
	embed = discord.Embed(description=text_of(message) or None, colour=GOLD, timestamp=message.created_at)
	embed.set_author(name=message.author.display_name[:256], icon_url=message.author.display_avatar.url)
	image = first_image(message)
	if image :
		embed.set_image(url=image)
	files = len(message.attachments) - any(image == a.url for a in message.attachments)
	if files :
		embed.set_footer(text=f"{files} {'more ' if image else ''}file{'s' if files != 1 else ''} in the original")
	if isinstance(source, discord.Thread) and message.id == source.id and isinstance(source.parent, discord.ForumChannel) :
		embed.title, embed.url = source.name[:256], source.jump_url
		if source.applied_tags :
			embed.add_field(name="Tags", value=discord.utils.escape_markdown(", ".join(t.name for t in source.applied_tags)))
		embed.add_field(name="Replies", value=str(source.message_count))
	return f"{emoji} **{stars}** in {source.mention}", embed


def first_image(message: discord.Message) -> str | None :
	"""The first picture, never one behind a spoiler."""
	for attachment in message.attachments :
		if (attachment.content_type or "").startswith("image/") and not attachment.is_spoiler() :
			return attachment.url
	if "||" in text_of(message) :  # the picture can belong to a hidden link
		return None
	for embed in message.embeds :
		if url := embed.image.url or (embed.thumbnail.url if embed.type in ("image", "gifv") else None) :
			return url
	return None


# == Removing ==

async def remove(guild: discord.Guild, message_id: int, tries: int = 0) -> None :
	"""Deletes the copy of a message, and forgets it once that worked."""
	entry = StarboardTransactions().get(message_id)
	if entry is None :
		return
	board = guild.get_channel(entry.starboard_channel_id)
	if board is not None :
		try :
			await board.get_partial_message(entry.starboard_message_id).delete()
		except discord.NotFound :
			pass
		except discord.HTTPException as e :
			logging.warning(f"Starboard: a copy in {guild.id} wasn't deleted: {e.status}")
			if tries < MAX_TRIES :
				Scheduler.schedule(guild.id, REMOVE_KIND, datetime.now(timezone.utc) + RETRY, target_id=message_id,
				                   details={"tries" : tries + 1})
				return
	StarboardTransactions().delete(message_id)


async def remove_later(bot: discord.Client, action: Scheduler.Action) -> None :
	"""The timed action: another try, or the author had their data removed (classes/gdpr/Sources.py)."""
	guild = bot.get_guild(action.guild_id)
	if guild is not None :
		await remove(guild, action.target_id, action.details.get("tries", 0))
