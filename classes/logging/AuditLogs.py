"""Moderation and server events in the server's logs, from Discord's audit log (overhaul item 04-4).

listeners/AuditLogListener.py passes every new entry to on_entry():

- moderation log: kicks, bans, unbans and pruned members, by anyone;
- server log: channels and their permissions, threads, roles, server settings, emoji, stickers and webhooks.

Timeouts, roles and nicknames of members are in the members log already (listeners/MemberLogs.py). Reordering channels
or roles isn't logged.

Every event is logged once:
- What this bot did is left out where the feature that did it has its own entry (OWN_ENTRY, and logged_already() for a
  post that automod deletes). The rest is logged like anyone else's, such as a post that the forum clean-up deleted.
- A kick or ban is also in the members log, as how the member left. If both logs use the same channel, only the entry
  here is posted: MemberLogs asks shown_here().

What happens in a channel that not everyone who reads the log can see stays inside: such an entry has the channel's
mention, which Discord only shows by name to those who can see it, and leaves out names, topics and reasons. Private
threads always count as such. The entries never have message content.

An entry can come before or after the event itself, and a deleted channel can only be looked up before. So whatever
goes is remembered for a few seconds (gone(), left()), and an entry about something unknown is tried once more after
SETTLE seconds. Nothing is stored.
"""
import asyncio
import time
from dataclasses import dataclass

import discord
from discord import AuditLogAction

from classes.kernel import Modules
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions import Overrides
from classes.permissions.Overrides import ChannelOverrides, MEMBER, Override, ROLE, Target
from classes.permissions.Writer import is_own_change

KEEP = 10.0
SETTLE = 2.0
VIEW = Overrides.bits("view_channel")

# What this bot does that the feature behind it logs: cases, the permission writer, and panic mode pausing invites.
OWN_ENTRY = frozenset({
	AuditLogAction.kick,
	AuditLogAction.guild_update,
	AuditLogAction.overwrite_create, AuditLogAction.overwrite_update, AuditLogAction.overwrite_delete,
})
# The start of the reason that Discord's audit log has for a channel the bot restored (classes/safety/ChannelRestore.py).
RESTORED = "Restored from the snapshot"
LEFT_HOW = {AuditLogAction.kick : "was kicked", AuditLogAction.ban : "was banned"}


@dataclass(frozen=True)
class Place :
	"""A channel or thread as it was, for when it's gone. The ignore lists can check it like a channel."""
	id: int
	name: str
	parent_id: int | None  # a thread's channel
	category_id: int | None
	private: bool  # a private thread
	overrides: ChannelOverrides | None  # None: unknown, so nobody is sure to see it

	@classmethod
	def of(cls, channel: discord.abc.GuildChannel | discord.Thread) -> "Place" :
		if not isinstance(channel, discord.Thread) :
			return cls(channel.id, channel.name, None, channel.category_id, False, Overrides.read(channel))
		return cls.thread(channel.guild, channel.id, channel.name, channel.parent_id, channel.is_private())

	@classmethod
	def thread(cls, guild: discord.Guild, thread_id: int, name: str, parent_id: int, private: bool) -> "Place" :
		parent = guild.get_channel(parent_id)
		return cls(thread_id, name, parent_id, parent and parent.category_id, private, parent and Overrides.read(parent))


# (server, id) -> when to forget it, and what it is. Everything is kept equally long, so the oldest is always first.
_remembered: dict[tuple[str, int, int], tuple[float, object]] = {}


def _remember(kind: str, guild_id: int, item_id: int, value: object) -> None :
	now = time.monotonic()
	for key in list(_remembered) :
		if _remembered[key][0] > now :
			break
		del _remembered[key]
	_remembered.pop((kind, guild_id, item_id), None)
	_remembered[(kind, guild_id, item_id)] = now + KEEP, value


def _recall(kind: str, guild_id: int, item_id: int) :
	until, value = _remembered.get((kind, guild_id, item_id), (0, None))
	return value if until > time.monotonic() else None


def gone(guild: discord.Guild, place: Place) -> None :
	"""Remembers a channel or thread that the bot is about to lose sight of."""
	_remember("place", guild.id, place.id, place)


def left(guild: discord.Guild, user: discord.abc.User) -> None :
	"""Remembers a member who left, so a kick or ban has their name."""
	_remember("user", guild.id, user.id, user)


def logged_already(guild: discord.Guild, thread_id: int) -> None :
	"""Call before deleting a post, if the feature logs that itself."""
	_remember("logged", guild.id, thread_id, True)


def reset() -> None :
	"""Forgets everything. For tests."""
	_remembered.clear()


def shown_here(entry: discord.AuditLogEntry) -> bool :
	"""Whether the moderation log has this kick, ban or timeout, in the same channel as the members log. Of the timeouts
	only this bot's are there, as cases."""
	if entry.action not in LEFT_HOW and not is_own_change(entry) :
		return False
	channel_id = LogRouter.channel_for(entry.guild.id, LogCategory.MODERATION)
	return channel_id is not None and channel_id == LogRouter.channel_for(entry.guild.id, LogCategory.MEMBERS)


# == Who can read it ==

def everyone_sees(guild: discord.Guild, log: ChannelOverrides, channel: ChannelOverrides) -> bool :
	"""Whether everyone who can read the log can see the channel too. When in doubt it says no. It goes by role, since
	going by member would take too long in a big server."""
	if any(_sees(guild, role, log) and not _sees(guild, role, channel) for role in guild.roles) :
		return False
	for target, override in channel.items() :  # someone who sees the log through another role can have this one too
		if override.deny & VIEW and target.id != guild.id and not log.get(target, Override()).deny & VIEW :
			return False
	members = [guild.get_member(target.id) for target, override in log.items()
	           if target.kind == MEMBER and override.allow & VIEW]
	return all(Overrides.held_with(member, channel) & VIEW for member in members if member)


def _sees(guild: discord.Guild, role: discord.Role, overrides: ChannelOverrides) -> bool :
	"""Whether someone with only this role sees a channel."""
	if role.permissions.administrator :
		return True
	everyone = overrides.get(Target(ROLE, guild.id), Override())
	held = (guild.default_role.permissions.value | role.permissions.value) & ~everyone.deny | everyone.allow
	own = Override() if role.is_default() else overrides.get(Target(ROLE, role.id), Override())
	return bool((held & ~own.deny | own.allow) & VIEW)


def _is_open(guild: discord.Guild, place: Place | None) -> bool :
	"""Whether the server log can say what is going on in a channel."""
	if place is None or place.private or place.overrides is None :
		return False
	log = guild.get_channel_or_thread(LogRouter.channel_for(guild.id, LogCategory.SERVER) or 0)
	if isinstance(log, discord.Thread) :
		log = log.parent
	return log is not None and everyone_sees(guild, Overrides.read(log), place.overrides)


# == Logging ==

def on_entry(entry: discord.AuditLogEntry) -> None :
	"""Logs a new audit log entry, if it's one of these events."""
	if not Modules.is_enabled(entry.guild.id, Modules.LOGGING) :
		return
	if is_own_change(entry) and entry.action in OWN_ENTRY :
		return
	kind = entry.action.name.partition("_")[0]
	if entry.action in LEFT_HOW or entry.action in (AuditLogAction.unban, AuditLogAction.member_prune) :
		_moderation(entry)
	elif kind in ("channel", "overwrite", "thread", "webhook") :
		_in_channel(entry)
	elif kind in ("role", "emoji", "sticker", "guild") :
		_post(entry, LogCategory.SERVER, entries.server_event(entry, _by(entry)))


def _by(entry: discord.AuditLogEntry) -> discord.abc.Snowflake | None :
	return entry.user or (discord.Object(entry.user_id) if entry.user_id else None)


def _post(entry: discord.AuditLogEntry, category: LogCategory, built: entries.LogEntry | None) -> None :
	"""Posts it, unless whoever did it is on an ignore list."""
	if built is not None and LogRouter.wants(entry.guild, category, member=_by(entry)) :
		LogRouter.post(entry.guild, category, built)


def _moderation(entry: discord.AuditLogEntry) -> None :
	by, target = _by(entry), entry.target
	if entry.action == AuditLogAction.member_prune :
		built = entries.members_pruned(entry.extra, by, entry.reason)
	else :
		user = target if isinstance(target, (discord.Member, discord.User)) else \
			_recall("user", entry.guild.id, target.id) or target
		if entry.action == AuditLogAction.unban :
			built = entries.member_unbanned(user, by, entry.reason)
		else :
			built = entries.member_left(user, LEFT_HOW[entry.action], by, entry.reason)
	_post(entry, LogCategory.MODERATION, built)


def _in_channel(entry: discord.AuditLogEntry, again: bool = True) -> None :
	"""An event in or about a channel. What the bot can't look up yet, or anymore, is tried once more."""
	guild, channel_id = entry.guild, _channel_id(entry)
	if is_own_change(entry) and not _worth_logging(entry) :
		return
	place = None
	if channel_id is not None :
		found = guild.get_channel_or_thread(channel_id)
		place = Place.of(found) if found is not None else _recall("place", guild.id, channel_id)
		if place is None and again :
			asyncio.get_running_loop().call_later(SETTLE, _in_channel, entry, False)
			return
	_post(entry, LogCategory.SERVER, entries.server_event(
		entry, _by(entry), place or (discord.Object(channel_id) if channel_id else None), _is_open(guild, place)))


def _worth_logging(entry: discord.AuditLogEntry) -> bool :
	"""What this bot does in channels. Of its changes to threads only closing and locking are news: it also opens quiet
	posts again and keeps their tags in order, all day long."""
	if entry.action == AuditLogAction.channel_create :
		return not (entry.reason or "").startswith(RESTORED)
	if entry.action == AuditLogAction.thread_delete :
		return not _recall("logged", entry.guild.id, entry.target.id)
	if entry.action == AuditLogAction.thread_update :
		after = entry.changes.after
		return bool(getattr(after, "archived", False) or hasattr(after, "locked"))
	return True


def _channel_id(entry: discord.AuditLogEntry) -> int | None :
	"""The channel it's about. A webhook's is only known when it's made, moved or deleted."""
	if not entry.action.name.startswith("webhook") :
		return entry.target.id
	channel = getattr(entry.changes.after, "channel", None) or getattr(entry.changes.before, "channel", None)
	return int(channel.id) if channel else None
