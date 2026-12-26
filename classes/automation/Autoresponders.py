"""Autoresponders (section 06, runbook item 06-5): the bot answers messages that match what staff set.

respond(message) is the one entry point, for a message that is allowed to stay. Whoever decides that calls it:

- Forum automod (listeners/ThreadAutoMod.py) checks messages in the server's registered forums, and calls it for the
  ones it lets through. waits_for_automod() says which messages those are.
- listeners/Autoresponders.py calls it for every other message.
- The automod engine (03-4) will check every message. It should then call respond() itself for what it lets through,
  and listeners/Autoresponders.py and waits_for_automod() can go.

A message gets at most one answer: from the oldest autoresponder that matches and isn't cooling down. Bots, webhooks
and Discord's own messages never get one, so the bot can't answer itself or another bot. The answer pings at most the
author (classes/automation/Actions.py).

Free servers can have 25; premium servers have no limit. When premium ends, the oldest 25 keep working and the rest
wait. add(), change() and remove() are the only write path; they raise Refused with the reason.
"""
import logging
from time import monotonic

import discord

from classes.automation import Actions, Embeds
from classes.automation.Actions import Reply
from classes.automation.Triggers import BadPattern, MatchType, Trigger, matching
from classes.automation.common import Refused, clean_name
from classes.discordcontrollers.forum.AutoMod import AutoMod
from classes.kernel import Modules
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.StaffScopes import MANAGE_AUTORESPONDERS, has_scope
from database.database import Autoresponders
from database.transactions.AutoresponderTransactions import AutoresponderTransactions

FREE_LIMIT = 25
# Seconds. The minimum keeps the bot from being used to flood a channel.
MIN_COOLDOWN, DEFAULT_COOLDOWN, MAX_COOLDOWN = 5, 30, 86400
# How many channels or roles one can be limited to: as many as Discord's menus let you pick.
MAX_LIMITS = 25

# Per server: the triggers that are on, each with its place in the list. Read on every message.
_cache: dict[int, list[tuple[int, Trigger]]] = {}
# Autoresponder ID -> when it last answered (monotonic).
_answered: dict[int, float] = {}

Embeds.register_use("autoresponders", lambda guild_id, embed_id : AutoresponderTransactions().names_with_embed(
	guild_id, embed_id))


# == Answering ==

def respond(message: discord.Message) -> bool :
	"""Answers the message if an autoresponder matches. Call it once per message, after automod let it through."""
	guild = message.guild
	if guild is None or not Modules.is_enabled(guild.id, Modules.AUTOMATION) :
		return False
	if message.author.bot or message.webhook_id is not None :
		return False
	if message.type not in (discord.MessageType.default, discord.MessageType.reply) :
		return False
	if ConfigData().is_ignored(message.channel) :
		return False
	now = monotonic()
	for trigger in matching(_triggers(guild.id), message) :
		row = trigger.key
		last = _answered.get(row.id)
		if last is not None and now - last < row.cooldown :
			continue
		_answered[row.id] = now
		Actions.run(message, [Reply(row.reply, row.embed_id)])
		return True
	return False


def waits_for_automod(message: discord.Message) -> bool :
	"""Whether forum automod checks this message, and so calls respond() for it if it may stay."""
	return (message.guild is not None and Modules.is_enabled(message.guild.id, Modules.FORUMS)
	        and not ConfigData().is_ignored(message.channel) and bool(AutoMod().is_enabled(message.channel)))


def _triggers(guild_id: int) -> list[Trigger] :
	if guild_id not in _cache :
		loaded = []
		for place, row in enumerate(AutoresponderTransactions().for_server(guild_id)) :
			if not row.enabled :
				continue
			try :
				loaded.append((place, Trigger(row.match_type, row.pattern, row.channel_ids, row.role_ids, key=row)))
			except ValueError :  # BadPattern: the limits were lowered since it was saved
				logging.warning(f"Autoresponder {row.id} in {guild_id} can't be used any more, skipping it")
		_cache[guild_id] = loaded
	everything = AccessControl().is_premium(guild_id)
	return [trigger for place, trigger in _cache[guild_id] if everything or place < FREE_LIMIT]


def forget(guild_id: int) -> None :
	"""Reads the server's autoresponders again at the next message, and ends their cooldowns."""
	for _, trigger in _cache.pop(guild_id, []) :
		_answered.pop(trigger.key.id, None)


# == Changing ==

def may_manage(member: discord.Member, channel_ids: list[int]) -> bool :
	"""Whether the member may manage an autoresponder limited to these channels. Without channels it works in the whole
	server, which someone whose staff group is limited to channels can't change."""
	if not channel_ids :
		return has_scope(member, MANAGE_AUTORESPONDERS)
	return all(has_scope(member, MANAGE_AUTORESPONDERS, member.guild.get_channel_or_thread(channel_id))
	           for channel_id in channel_ids)


def check_new(guild_id: int, name: str, match_type: str, pattern: str) -> tuple[str, str] :
	"""The name and pattern as they are stored. Raises Refused if a new one can't have them, or the server is full."""
	name, pattern = clean_name(name), check_pattern(match_type, pattern)
	rows = AutoresponderTransactions().for_server(guild_id)
	if any(row.name == name for row in rows) :
		raise Refused(f"There already is an autoresponder called `{name}`.")
	if len(rows) >= FREE_LIMIT and not AccessControl().is_premium(guild_id) :
		raise Refused(f"Free servers can have {FREE_LIMIT} autoresponders. Premium has no limit.")
	return name, pattern


def check_pattern(match_type: str, pattern: str) -> str :
	try :
		return Trigger(match_type, pattern).pattern
	except BadPattern as e :
		raise Refused(str(e)) from e


def add(guild: discord.Guild, name: str, match_type: MatchType | str, pattern: str, reply: Reply, *,
        channels: list[int] = (), roles: list[int] = (), cooldown: int = DEFAULT_COOLDOWN) -> Autoresponders :
	Actions.check(guild, reply)
	name, pattern = check_new(guild.id, name, match_type, pattern)
	try :
		return AutoresponderTransactions().add(guild.id, name, match_type=str(match_type), pattern=pattern,
		                                       reply=reply.text, embed_id=reply.embed_id, **_limits(channels, roles),
		                                       cooldown=_clamp(cooldown))
	finally :
		forget(guild.id)


def change(guild: discord.Guild, name: str, *, match_type: str | None = None, pattern: str | None = None,
           reply: Reply | None = None, channels: list[int] | None = None, roles: list[int] | None = None,
           cooldown: int | None = None, enabled: bool | None = None) -> Autoresponders :
	"""Changes what is given and returns the result."""
	row = AutoresponderTransactions().by_name(guild.id, name)
	if row is None :
		raise Refused("That autoresponder was removed.")
	columns = _limits(channels, roles)
	if match_type is not None or pattern is not None :
		columns["match_type"] = str(match_type or row.match_type)
		columns["pattern"] = check_pattern(columns["match_type"], row.pattern if pattern is None else pattern)
	if reply is not None :
		Actions.check(guild, reply)
		columns |= {"reply" : reply.text, "embed_id" : reply.embed_id}
	if cooldown is not None :
		columns["cooldown"] = _clamp(cooldown)
	if enabled is not None :
		columns["enabled"] = enabled
	if not columns :
		return row
	try :
		changed = AutoresponderTransactions().update(guild.id, name, **columns)
	finally :
		forget(guild.id)
	if changed is None :
		raise Refused("That autoresponder was removed.")
	return changed


def remove(guild_id: int, name: str) -> bool :
	try :
		return AutoresponderTransactions().remove(guild_id, name)
	finally :
		forget(guild_id)


def _limits(channels, roles) -> dict[str, str] :
	given = {"channels" : channels, "roles" : roles}
	if any(ids is not None and len(ids) > MAX_LIMITS for ids in given.values()) :
		raise Refused(f"Pick at most {MAX_LIMITS} channels and {MAX_LIMITS} roles.")
	return {column : ",".join(str(i) for i in sorted(ids)) for column, ids in given.items() if ids is not None}


def _clamp(cooldown: int) -> int :
	return min(max(cooldown, MIN_COOLDOWN), MAX_COOLDOWN)
