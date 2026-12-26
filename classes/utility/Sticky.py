"""Sticky messages: a message that stays at the bottom of a channel (section 13, runbook item 13-1).

When someone posts, the bot deletes its copy and posts it again: a moment later (SETTLE), so that an answer by a bot
comes first, and at most once every EVERY seconds per channel. A channel never has more than one repost waiting,
however busy it is, and they go through the queue's low lane.

Never two copies:
- The old copy goes first. If Discord doesn't delete it, no new one is posted; the next message tries again.
- That a post is on its way is saved before it is sent (posting_since). If the bot stops right then, it doesn't know
  whether the message arrived: it looks for it in the channel before posting again.
- The queue runs one task at a time, and a sticky message that was removed while its repost was on its way is deleted
  again.

Messages by bots and webhooks don't move it: not this bot's own copies, and two bots with a sticky message in one
channel would keep each other going forever. A copy that someone deletes comes back with the next message.

A copy pings nobody and makes no notification. Slowmode doesn't hold bots back, and a locked channel leaves the bot
its own permissions. Automod decides first (listeners/Sticky.py), so a message it removes doesn't count.

Without premium the server's FREE_LIMIT oldest ones work and link buttons are left off; the rest stays stored. The last
copy of one that stopped stays in the channel.
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlsplit

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation import Embeds
from classes.automation.Actions import typed_reply
from classes.automation.common import Refused
from classes.kernel import Modules
from classes.kernel.AccessControl import AccessControl
from classes.kernel.EmbedReplies import split
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import MANAGE_STICKY, has_scope
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Refusals import need
from database.database import StickyMessages
from database.transactions.StickyTransactions import StickyTransactions

FREE_LIMIT = 3
EVERY = 15.0
SETTLE = 2.0
MAX_BUTTONS, MAX_LABEL, MAX_LINK = 5, 80, 512
PERMISSIONS = ["view_channel", "send_messages", "read_message_history"]
PURPOSE = "keep a sticky message at the bottom of the channel"


@dataclass
class _Turn :
	"""What is going on with one channel's sticky message."""
	latest: int = 0  # the newest message that isn't ours
	posted: int = 0  # our copy, 0 if the last try didn't work
	tried_at: float = float("-inf")
	timer: asyncio.TimerHandle | None = None
	task: object = None
	busy: asyncio.Lock = field(default_factory=asyncio.Lock)


_turns: dict[int, _Turn] = {}
# Channel -> its server, and how many older ones that server has. None until first used: every message asks.
_places: dict[int, tuple[int, int]] | None = None
# Copies being deleted, for the message log: after a restart it can't see that they were the bot's own.
_deleting: set[int] = set()


# == Which ones ==

def places() -> dict[int, tuple[int, int]] :
	global _places
	if _places is None :
		_places = StickyTransactions().places()
	return _places


def forget() -> None :
	"""Reads them from the database again the next time. Call it after adding or removing one."""
	global _places
	_places = None


def reset() -> None :
	"""Forgets everything. For tests."""
	for turn in _turns.values() :
		if turn.timer :
			turn.timer.cancel()
	_turns.clear()
	_deleting.clear()
	forget()


def is_active(channel_id: int) -> bool :
	"""Whether this channel has a sticky message that is kept at the bottom."""
	server_id, older = places().get(channel_id, (None, 0))
	return server_id is not None and Modules.is_enabled(server_id, Modules.UTILITY) \
		and (older < FREE_LIMIT or AccessControl().is_premium(server_id))


def is_own_copy(message_id: int) -> bool :
	"""Whether this deleted message was a copy that the bot replaced."""
	if message_id in _deleting :
		_deleting.discard(message_id)
		return True
	return False


def for_guild(guild: discord.Guild) -> list[StickyMessages] :
	"""The server's sticky messages, oldest first. Those of channels that were deleted go."""
	rows = StickyTransactions().for_server(guild.id)
	if guild.unavailable :  # then the bot has no channels in memory
		return rows
	gone = [row.channel_id for row in rows if guild.get_channel(row.channel_id) is None]
	for channel_id in gone :
		remove(channel_id)
	return [row for row in rows if row.channel_id not in gone]


# == Changing ==

def check_channel(by: discord.Member, channel: discord.TextChannel, action: str = "set up") -> None :
	"""Refuses a channel where the member's staff group doesn't work."""
	if not has_scope(by, MANAGE_STICKY, channel) :
		raise Refused(f"You can't {action} a sticky message in {channel.mention}.")


def check_place(by: discord.Member, channel: discord.TextChannel) -> None :
	"""Refuses a channel that can't get a sticky message from this member."""
	check_channel(by, channel)
	need(channel, PERMISSIONS, PURPOSE)


def save(channel: discord.TextChannel, text: str, embed_name: str, buttons: str = "") -> StickyMessages :
	"""Saves what staff typed and posts it. Raises Refused if it can't be used."""
	guild = channel.guild
	reply, links = typed_reply(guild, text, embed_name), read_buttons(buttons)
	premium = AccessControl().is_premium(guild.id)
	others = [row for row in for_guild(guild) if row.channel_id != channel.id]
	if len(others) >= FREE_LIMIT and not premium and channel.id not in places() :
		raise Refused(f"Free servers can have {FREE_LIMIT} sticky messages. Premium has no limit.")
	if links and not premium :
		raise Refused("Buttons on a sticky message are a premium feature.")
	stored = json.dumps(links) if links else None
	if not premium and (row := StickyTransactions().get(channel.id)) :
		stored = row.buttons  # for when premium is back
	StickyTransactions().save(channel.id, guild.id, reply.text or "", reply.embed_id, stored)
	forget()
	Queue().add(_post(channel, staff=True), priority=2)
	return StickyTransactions().get(channel.id)


def remove(channel_id: int) -> StickyMessages | None :
	"""Removes a channel's sticky message; delete_copy() does the rest. Returns what it was."""
	row = StickyTransactions().remove(channel_id)
	forget()
	turn = _turns.pop(channel_id, None)
	if turn and turn.timer :
		turn.timer.cancel()
	return row


def delete_copy(channel: discord.TextChannel, row: StickyMessages) -> None :
	"""Deletes what is left in the channel of a sticky message that was removed."""
	if row.last_message_id or row.posting_since :
		Queue().add(_take_away(channel, row), priority=2)


def read_buttons(text: str) -> list[list[str]] :
	"""Link buttons as staff type them: one per line, "Label | https://...". Raises Refused."""
	found = []
	for line in filter(None, map(str.strip, text.splitlines())) :
		label, _, link = (part.strip() for part in line.rpartition("|"))
		if not label or len(label) > MAX_LABEL :
			raise Refused(f"Write each button on its own line as `Label | https://...`, with a label of at most {MAX_LABEL} "
			              f"characters.")
		if not _is_link(link) :
			raise Refused(f"The link of a button must start with https:// and can have at most {MAX_LINK} characters.")
		found.append([label, link])
	if len(found) > MAX_BUTTONS :
		raise Refused(f"A sticky message can have at most {MAX_BUTTONS} buttons.")
	return found


def show_buttons(row: StickyMessages | None) -> str :
	"""The buttons as staff type them."""
	return "\n".join(f"{label} | {link}" for label, link in json.loads(row.buttons)) if row and row.buttons else ""


def _is_link(link: str) -> bool :
	try :
		parts = urlsplit(link)
		return parts.scheme == "https" and "." in (parts.hostname or "").strip(".") and len(link) <= MAX_LINK \
			and not any(character.isspace() for character in link)
	except ValueError :
		return False


# == Staying at the bottom ==

def saw(channel: discord.TextChannel, message_id: int) -> None :
	"""Someone posted in a channel with an active sticky message."""
	turn = _turns.setdefault(channel.id, _Turn())
	turn.latest = max(turn.latest, message_id)
	_wake(channel, turn)


def catch_up(guild: discord.Guild) -> None :
	"""After a restart: moves the sticky messages of channels where someone posted meanwhile."""
	rows = {row.channel_id : row for row in for_guild(guild)} if any(
		server_id == guild.id for server_id, _ in places().values()) else {}
	for channel_id, row in rows.items() :
		channel = guild.get_channel(channel_id)
		if channel and is_active(channel_id) and (channel.last_message_id or 0) > (row.last_message_id or 0) :
			saw(channel, channel.last_message_id)


def _wake(channel: discord.TextChannel, turn: _Turn) -> None :
	"""Books the next repost, unless one is coming already."""
	# Looked up in the queue instead of remembered: /restart_queue can empty it.
	if turn.timer is None and not turn.busy.locked() and turn.task not in Queue().low_priority_queue :
		wait = max(SETTLE, turn.tried_at + EVERY - time.monotonic())
		turn.timer = asyncio.get_running_loop().call_later(wait, _enqueue, channel, turn)


def _enqueue(channel: discord.TextChannel, turn: _Turn) -> None :
	turn.timer = None
	turn.task = _post(channel)
	Queue().add(turn.task, priority=0)


async def _post(channel: discord.TextChannel, staff: bool = False) -> None :
	"""Moves the sticky message to the bottom, in the queue. `staff`: it was just changed, so it's always posted again."""
	turn = _turns.setdefault(channel.id, _Turn())
	async with turn.busy :
		row = StickyTransactions().get(channel.id)
		if row is None or not is_active(channel.id) :
			return
		if not staff and time.monotonic() - turn.tried_at >= EVERY and row.last_message_id \
				and row.last_message_id > turn.latest :
			return  # it's at the bottom
		if staff or time.monotonic() - turn.tried_at >= EVERY :
			turn.tried_at, turn.posted = time.monotonic(), 0
			turn.posted = await _replace(channel, row) or 0
	if turn.posted and turn.latest > turn.posted and _turns.get(channel.id) is turn :
		_wake(channel, turn)  # someone was just ahead of it


async def _replace(channel: discord.TextChannel, row: StickyMessages) -> int | None :
	"""Deletes the old copy and posts a new one. Returns its ID, or None if that didn't work."""
	message = _build(channel.guild, row)
	if message is None :
		return None
	if missing := check_missing_channel_permissions(channel, [*PERMISSIONS, *(["embed_links"] if row.embed_id else [])]) :
		await PermissionNotice.notify(channel.guild, channel=channel, missing=missing, purpose=PURPOSE)
		return None
	if not await _take_away(channel, row) or not StickyTransactions().posting(channel.id) :
		return None
	try :
		sent = await channel.send(**message, silent=True, allowed_mentions=discord.AllowedMentions.none())
	except discord.DiscordServerError :
		raise  # it may have arrived: the next try looks for it
	except discord.HTTPException as e :
		logging.warning(f"The sticky message of {channel.id} was refused: {e.status} {e.code}")
		StickyTransactions().posted(channel.id, None)
		return None
	if not StickyTransactions().posted(channel.id, sent.id) :
		await _delete(channel, sent.id)  # removed by staff meanwhile
		return None
	return sent.id


def _build(guild: discord.Guild, row: StickyMessages) -> dict | None :
	"""What to post. None if nothing is left, because its embed is gone."""
	context = {"server" : guild.name, "member_count" : guild.member_count or 0}
	embed = Embeds.saved_embed(guild.id, row.embed_id, context) if row.embed_id else None
	if not row.text and embed is None :
		return None
	message = {"content" : row.text or None} | ({"embed" : embed} if embed else {})
	if row.buttons and AccessControl().is_premium(guild.id) :
		message["view"] = view = discord.ui.View(timeout=None)
		for label, link in json.loads(row.buttons) :
			view.add_item(discord.ui.Button(label=label, url=link))
	return message


async def _take_away(channel: discord.TextChannel, row: StickyMessages) -> bool :
	"""Deletes the copy in the channel, also one the bot doesn't know the ID of. False if one may be left."""
	if row.last_message_id and not await _delete(channel, row.last_message_id) :
		return False
	if row.posting_since is None :
		return True
	try :
		async for message in channel.history(after=row.posting_since - timedelta(minutes=1), limit=50, oldest_first=True) :
			if _is_copy(message, channel.guild, row) and not await _delete(channel, message.id) :
				return False
	except discord.HTTPException as e :
		logging.warning(f"Couldn't look for a lost sticky message in {channel.id}: {e.status}")
		return False
	return True


def _is_copy(message: discord.Message, guild: discord.Guild, row: StickyMessages) -> bool :
	if message.author.id != guild.me.id or not message.flags.suppress_notifications :
		return False
	# As it was sent, or as it is: a saved embed can look like a text of the bot.
	return any(text == row.text and bool(embeds) == bool(row.embed_id)
	           for text, embeds in (split(message), (message.content, message.embeds)))


async def _delete(channel: discord.TextChannel, message_id: int) -> bool :
	"""True if it's gone."""
	_deleting.add(message_id)
	try :
		await channel.get_partial_message(message_id).delete()
		return True
	except discord.NotFound :
		_deleting.discard(message_id)
		return True
	except discord.HTTPException as e :
		_deleting.discard(message_id)
		logging.warning(f"The old sticky message in {channel.id} couldn't be deleted: {e.status} {e.code}")
		return False


Embeds.register_use("sticky messages", lambda guild_id, embed_id : [
	f"channel {row.channel_id}" for row in StickyTransactions().for_server(guild_id) if row.embed_id == embed_id])
