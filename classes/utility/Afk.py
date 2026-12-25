"""AFK: members say they're away with /afk (section 13, runbook item 13-6).

Someone who mentions them gets an automatic reply, at most once per channel every few minutes. The member's next
message in the server ends it, and shows where they were mentioned. Without one it ends 30 days after it was set: the
retention runner calls expire(), which also takes [AFK] off their nickname. Nothing is posted then.

on_message() runs for every message on every server, so who is away is kept in memory: a message only reaches the
database if it ends an AFK status or mentions a member who is away. Every change goes to afk_status first and then to
memory; load() reads the table back when the bot starts.

The reply is a member's own text posted by the bot: it's one line, pings nobody, and shows no link previews. It stays
out of the logs too, which is why the queued functions below never get the text itself.
"""
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import discord
from discord.utils import format_dt

from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from database.database import AfkStatus
from database.transactions.AfkTransactions import AfkTransactions
from resources.configs.ConfigMapping import ConfigMapping

MAX_MESSAGE = 200
MAX_MISSED = 20
# Seconds between two replies about the same member in one channel.
REPLY_EVERY = 300
# The most members one reply names. The others are named the next time someone mentions them.
MAX_NAMED = 5
# The list of missed mentions is only of use to the member, so it goes away again.
WELCOME_SECONDS = 120
PREFIX = "[AFK] "
MAX_NICKNAME = 32
# The longest an AFK status lasts, counted from when it was set. A new message for it doesn't start that over.
RETENTION_DAYS = 30


@dataclass(eq=False)
class Away :
	"""A member who is away."""
	message: str = field(repr=False)
	since: datetime
	missed: list[tuple[int, int]] = field(default_factory=list)  # channel id, message id
	nickname_changed: bool = False
	replied: dict[int, float] = field(default_factory=dict, repr=False)  # channel id: when, by time.monotonic()


# Who is away: server id, then member id.
_away: dict[int, dict[int, Away]] = {}


def load() -> None :
	"""Reads everyone who is away into memory. Called when the bot starts."""
	_away.clear()
	for row in AfkTransactions().all() :
		_away.setdefault(row.server_id, {})[row.user_id] = Away(
			row.message, row.since, [tuple(place) for place in json.loads(row.missed)], row.nickname_changed)


def get(guild_id: int, user_id: int) -> Away | None :
	return _away.get(guild_id, {}).get(user_id)


def set_away(member: discord.Member, message: str = "") -> None :
	"""Marks the member as away. If they already were, only the message changes."""
	guild = member.guild
	old = get(guild.id, member.id)
	rename = _wants_prefix(member) and not (old and old.nickname_changed)
	away = Away(" ".join(message.split())[:MAX_MESSAGE], old.since if old else datetime.now(timezone.utc),
	            old.missed if old else [], rename or bool(old and old.nickname_changed), old.replied if old else {})
	AfkTransactions().save(AfkStatus(server_id=guild.id, user_id=member.id, message=away.message, since=away.since,
	                                 missed=json.dumps(away.missed), nickname_changed=away.nickname_changed))
	_away.setdefault(guild.id, {})[member.id] = away
	if rename :
		Queue().add(_add_prefix(member))


def forget(guild_id: int, user_id: int | None = None) -> None :
	"""Deletes a member's status, or a whole server's. Nothing is posted."""
	if guild_id not in _away or (user_id is not None and user_id not in _away[guild_id]) :
		return
	AfkTransactions().delete(guild_id, user_id)
	if user_id is not None :
		del _away[guild_id][user_id]
	if user_id is None or not _away[guild_id] :
		del _away[guild_id]


def expire(bot: discord.Client, days: int) -> int :
	"""Ends every status that was set over `days` ago. Returns how many. A changed nickname is put back first, by a queued
	task that then deletes the status: after a restart or an outage the next day's run does it."""
	before, ended = datetime.now(timezone.utc) - timedelta(days=days), 0
	for guild_id, members in list(_away.items()) :
		guild = bot.get_guild(guild_id)
		for user_id, away in list(members.items()) :
			if away.since >= before :
				continue
			if away.nickname_changed and guild is not None :
				if guild.unavailable :
					continue  # tomorrow
				Queue().add(_expire(guild, user_id, away), priority=0)
			else :
				forget(guild_id, user_id)
			ended += 1
	return ended


def on_message(message: discord.Message) -> None :
	"""A member's message in a server: they're back if they were away, and those they mention may be away."""
	guild = message.guild
	if guild.id not in _away or not Modules.is_enabled(guild.id, Modules.UTILITY) :
		return
	if get(guild.id, message.author.id) :
		_welcome_back(message)
	mentioned = {user : away for user in message.mentions if (away := get(guild.id, user.id))}
	if not mentioned :
		return
	for user, away in mentioned.items() :
		if len(away.missed) < MAX_MISSED and _can_see(message.channel, user) :
			missed = [*away.missed, (message.channel.id, message.id)]
			AfkTransactions().set_missed(guild.id, user.id, json.dumps(missed))
			away.missed = missed
	if not _can_post(message) :
		return
	now = time.monotonic()
	due = [user.id for user, away in mentioned.items()
	       if message.channel.id not in away.replied or now - away.replied[message.channel.id] >= REPLY_EVERY][:MAX_NAMED]
	for user_id in due :
		get(guild.id, user_id).replied[message.channel.id] = now
	if due :
		Queue().add(_say_away(message.channel, guild.id, due))


def _welcome_back(message: discord.Message) -> None :
	guild, member = message.guild, message.author
	away = get(guild.id, member.id)
	forget(guild.id, member.id)
	if away.nickname_changed :
		Queue().add(_remove_prefix(guild, member.id))
	if _can_post(message) :
		Queue().add(_say_back(message.channel, guild.id, member.id, away.missed))


def _can_post(message: discord.Message) -> bool :
	"""Whether the bot may answer here. It says nothing where it can't, or where the server told it to stay out."""
	channel = message.channel
	if ConfigData().is_ignored(channel) :
		return False
	try :
		allowed = channel.permissions_for(message.guild.me)
	except discord.ClientException :  # a thread whose channel the bot can't see
		return False
	send = allowed.send_messages_in_threads if isinstance(channel, discord.Thread) else allowed.send_messages
	return allowed.view_channel and send


def _can_see(channel, user: discord.Member | discord.User) -> bool :
	"""Whether a missed mention may be listed: staff who name a member in a channel they can't see stay unseen."""
	try :
		return isinstance(user, discord.Member) and channel.permissions_for(user).view_channel
	except discord.ClientException :
		return False


# == Queued: what the bot posts ==
# Their channel isn't called `channel`: the queue would send staff a permission notice if posting fails, and an AFK
# reply isn't worth one.

async def _say_away(place: discord.abc.Messageable, guild_id: int, user_ids: list[int]) -> None :
	lines = []
	for user_id in user_ids :
		away = get(guild_id, user_id)
		if away is not None :  # not back in the meantime
			# "](": no links that show another address.
			text = f": {away.message.replace('](', '] (')}" if away.message else "."
			lines.append(f"💤 <@{user_id}> went AFK {format_dt(away.since, 'R')}{text}")
	if lines :
		await place.send("\n".join(lines), allowed_mentions=discord.AllowedMentions.none(), suppress_embeds=True)


async def _say_back(place: discord.abc.Messageable, guild_id: int, user_id: int, missed: list[tuple[int, int]]) -> None :
	text = f"Welcome back, <@{user_id}>. You're no longer AFK."
	if missed :
		title = "You were mentioned here" if len(missed) < MAX_MISSED else f"Your first {MAX_MISSED} mentions"
		links = (f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}" for channel_id, message_id in missed)
		text = "\n".join([f"{text} {title}:", *links])
	await place.send(text, allowed_mentions=discord.AllowedMentions.none(), delete_after=WELCOME_SECONDS)


# == The nickname ==

def _wants_prefix(member: discord.Member) -> bool :
	"""Whether the server wants [AFK] in nicknames, and this one can have it: Discord lets a bot rename only members
	below its own role, never the owner. A name that would get too long stays as it is."""
	guild = member.guild
	return (ConfigData().get_toggle(guild.id, ConfigMapping.AFK_NICKNAME)
	        and not member.display_name.startswith(PREFIX)
	        and len(PREFIX + member.display_name) <= MAX_NICKNAME
	        and guild.me is not None and guild.me.guild_permissions.manage_nicknames
	        and member.id != guild.owner_id and guild.me.top_role > member.top_role)


async def _add_prefix(member: discord.Member) -> None :
	if get(member.guild.id, member.id) and not member.display_name.startswith(PREFIX) :
		await member.edit(nick=PREFIX + member.display_name, reason="AFK")


async def _expire(guild: discord.Guild, user_id: int, away: Away) -> None :
	if get(guild.id, user_id) is not away :
		return  # back, or their message changed
	try :
		await _remove_prefix(guild, user_id)
	except discord.DiscordServerError :
		logging.info(f"An AFK status in {guild.id} couldn't be ended; trying again tomorrow")
		return
	except discord.HTTPException as e :  # they left, or the bot may not rename them any more
		logging.info(f"An AFK nickname in {guild.id} couldn't be put back: {e.status}")
	if get(guild.id, user_id) is away :
		forget(guild.id, user_id)


async def _remove_prefix(guild: discord.Guild, user_id: int) -> None :
	"""Asks Discord for the nickname first: the cache can still have the one from before the prefix. If someone changed
	it since, it stays."""
	member = await guild.fetch_member(user_id)
	if member.nick and member.nick.startswith(PREFIX) :
		name = member.nick.removeprefix(PREFIX)
		# The same as their own name: they had no nickname.
		await member.edit(nick=None if name == (member.global_name or member.name) else name, reason="No longer AFK")
