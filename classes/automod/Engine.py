"""The automod engine: runs a server's rules on every new and edited message (section 03, runbook item 03-4).

	verdict = await check(message)      # in a listener; every listener that asks about a message gets the same answer
	if verdict.removed : ...            # the message is gone, or is about to be

check() decides and returns at once. What follows (deleting, punishing, storing, logging) runs in the queue's high
lane. A message goes through the server's own rules first, then, in a registered forum, through the forum's checks.

For other features:
- `await check(message)` in an on_message listener, before reacting to a message that automod may remove.
- `acted_on(message_id)`: whether automod did something about a recent message, for code without the message itself.
- `on_hit(handler)`: calls handler(Handled) after every hit, for counting them or for panic mode.
- `text_problem(member, text)`: why a member's text can't be posted by the bot for them (/afk).
- `word_problem(guild_id, text)`: why a name can't be used, by the server's word rules (/boostrole).
- `Rules.exempt_role(guild_id, role_id)`: lets a role past rules.

Who is skipped: bots, webhooks, Discord's own messages, channels on the ignore list, members with the
"automod.exempt" scope, and per rule its exempt roles and channels. Forum checks have their own staff scope.

If a message breaks several rules, the strongest action is carried out once, and every rule is stored as an
infraction. Every action but "log" deletes the message. Punishing goes through classes/moderation/Cases.py.
"""
import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import monotonic

import discord

from classes.automod import Infractions, Rules
from classes.automod.Rules import Loaded
from classes.automod.rules import Done, Forum, Hit, Seen
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import AUTOMOD_EXEMPT, has_scope
from classes.logging import AuditLogs, entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation import Cases
from classes.moderation.Cases import CaseError
from classes.support.PermissionNotice import PermissionNotice
from data.enums.AutoMod import Action, SEVERITY
from data.enums.Cases import CaseSource, CaseType

ORDINARY = (discord.MessageType.default, discord.MessageType.reply)
# How many recent messages, punishments and floods are remembered, for the whole bot.
REMEMBERED = 5000


@dataclass(frozen=True)
class Verdict :
	"""What automod decided about a message."""
	removed: bool = False
	rules: tuple[str, ...] = ()  # the kinds of rule it broke
	# The forum checks' own answer (AutoMod.run()): None is a warning that no log wanted.
	forum: bool | None = True

	@property
	def acted(self) -> bool :
		return bool(self.rules)


@dataclass(frozen=True)
class Handled :
	"""A hit that was dealt with, for on_hit() handlers. The first rule is the one that decided."""
	guild: discord.Guild
	member: discord.Member | discord.User
	channel: discord.abc.Messageable
	rules: tuple[str, ...]
	action: Action


PASSED = Verdict()


class _Recent(OrderedDict) :
	"""A dict that forgets its oldest entries."""

	def __setitem__(self, key, value) -> None :
		super().__setitem__(key, value)
		self.move_to_end(key)
		if len(self) > REMEMBERED :
			self.popitem(last=False)


# (message ID, time of the edit) -> the task that judges it, or judged it.
_judged: _Recent = _Recent()
_acted: _Recent = _Recent()  # message ID -> Verdict
_bursts: _Recent = _Recent()  # (server, member, rule) -> when it was last broken
_punished: _Recent = _Recent()  # (server, member) -> when they were last timed out or kicked, and for how long
_handlers: list[Callable[[Handled], None]] = []


def reset() -> None :
	"""Forgets every recent message. For tests."""
	for memory in (_judged, _acted, _bursts, _punished) :
		memory.clear()


def on_hit(handler: Callable[[Handled], None]) -> None :
	"""Calls handler after every hit. Adding the same one again changes nothing."""
	if handler not in _handlers :
		_handlers.append(handler)


def acted_on(message_id: int) -> bool :
	return message_id in _acted


def changed(before: discord.Message | None, after: discord.Message) -> bool :
	"""Whether an edit changed what a member wrote or attached. Discord also reports link previews and pins as edits."""
	return before is None or before.content != after.content or \
		{a.id for a in before.attachments} != {a.id for a in after.attachments}


# == Deciding ==

async def check(message: discord.Message) -> Verdict :
	"""Judges a message once, however many listeners ask. Never raises: what can't be judged passes."""
	guild = message.guild
	if guild is None or not Modules.is_enabled(guild.id, Modules.AUTOMOD) or ConfigData().is_ignored(message.channel) :
		return PASSED
	forum = Modules.is_enabled(guild.id, Modules.FORUMS) and Forum.applies(message.channel)
	if not forum and not Rules.for_server(guild.id) :
		return PASSED
	key = (message.id, getattr(message, "edited_at", None))
	if key not in _judged :
		_judged[key] = asyncio.ensure_future(_judge(message, forum))
	return await asyncio.shield(_judged[key])


async def _judge(message: discord.Message, forum: bool) -> Verdict :
	try :
		if message.author.id == getattr(message.guild.me, "id", None) :
			return PASSED  # its own messages, such as a promoted post, aren't a member's
		verdict = _enforce(message, await _hits(message))
		if forum and not verdict.removed :
			verdict = await _judge_post(message, verdict)
		if verdict.acted :
			_acted[message.id] = verdict
		return verdict
	except Exception as e :
		# Only the kind of error: its text could quote the message.
		logging.error(f"Automod failed on message {message.id}: {type(e).__name__}")
		return PASSED


async def _judge_post(message: discord.Message, verdict: Verdict) -> Verdict :
	result, hit = await Forum.check(message)
	if hit is None :
		return Verdict(result is False, verdict.rules, result)
	kind, action = hit
	if not message.author.bot :
		Queue().add(_store_post(message, kind, action), priority=0)
	return Verdict(result is False, (*verdict.rules, kind), result)


async def _store_post(message: discord.Message, kind: str, action: Action) -> None :
	Infractions.record(message.guild.id, message.author.id, message.channel.id, [(None, kind, action)])
	_tell(Handled(message.guild, message.author, message.channel, (kind,), action))


def _skipped(message: discord.Message) -> bool :
	"""Whether the server's own rules leave this author alone."""
	author = message.author
	return author.bot or message.webhook_id is not None or message.type not in ORDINARY or (
			hasattr(author, "guild_permissions") and has_scope(author, AUTOMOD_EXEMPT, message.channel))


async def _hits(message: discord.Message) -> list[tuple[Loaded, Hit]] :
	rules = Rules.for_server(message.guild.id)
	if not rules or _skipped(message) :
		return []
	seen = Seen.of(message)
	places = _places(message.channel)
	roles = _role_ids(message.author)
	found = []
	for loaded in rules :
		if loaded.channels.isdisjoint(places) and loaded.roles.isdisjoint(roles) :
			hit = await _try(loaded, seen)
			if hit is not None :
				found.append((loaded, hit))
	return found


async def _try(loaded: Loaded, seen: Seen) -> Hit | None :
	"""One rule on one message. A rule that fails lets the message through; the others still run."""
	try :
		hit = loaded.rule.check(seen)
		return hit if hit is None else await loaded.rule.confirm(seen, hit)
	except Exception as e :
		logging.error(f"Automod rule {loaded.id} ({loaded.rule.kind}) failed: {type(e).__name__}")
		return None


def _places(channel) -> set[int] :
	"""The IDs an exemption can name for this channel: itself, a thread's channel, and the category."""
	parent = channel.parent if isinstance(channel, discord.Thread) else channel
	return {channel.id, getattr(channel, "parent_id", None), getattr(parent, "category_id", None)}


def _role_ids(member) -> set[int] :
	return {role.id for role in getattr(member, "roles", ())}


def _enforce(message: discord.Message, hits: list[tuple[Loaded, Hit]]) -> Verdict :
	"""Queues what has to happen about these hits."""
	if not hits :
		return PASSED
	hits.sort(key=lambda pair : (SEVERITY[pair[0].action], pair[0].duration or timedelta()), reverse=True)
	main = hits[0][0]
	repeat = False
	if main.rule.burst :
		key, now = (message.guild.id, message.author.id, main.id), monotonic()
		repeat = key in _bursts and now - _bursts[key] < main.rule.burst
		_bursts[key] = now
	removed = main.action != Action.LOG
	Queue().add(_Work(message, hits, repeat).run(), priority=2 if removed else 0)
	return Verdict(removed, tuple(loaded.rule.kind for loaded, _ in hits))


# == Carrying out ==

class _Work :
	"""Everything that happens about one message, as one task in the queue."""

	def __init__(self, message: discord.Message, hits: list[tuple[Loaded, Hit]], repeat: bool) :
		self.message = message
		self.hits = hits
		self.main, self.hit = hits[0]
		self.done = Done(self.main.action, repeat=repeat)

	async def run(self) -> None :
		if self.main.action != Action.LOG :
			self.done.deleted = await _delete(self.message)
			await self._punish()
			await _delete_others(self.message.guild, self.hit.others)
			if not self.done.deleted :
				self.done.problem = f"{self.done.problem} I couldn't delete the message.".strip()
				if self.done.action == Action.DELETE :
					self.done.action = Action.LOG
		self._store()
		self._log()
		_tell(Handled(self.message.guild, self.message.author, self.message.channel,
		              tuple(loaded.rule.kind for loaded, _ in self.hits), self.done.action))

	async def _punish(self) -> None :
		action, duration, done = self.main.action, self.main.duration, self.done
		if action == Action.DELETE :
			return
		guild, member = self.message.guild, self.message.author
		done.action = Action.DELETE  # until it worked
		done.repeat = done.repeat or self._was_punished(action, duration)
		if done.repeat :
			return
		reason = f"{self.main.rule.says} in <#{self.message.channel.id}>"
		try :
			done.case = await Cases.open_case(guild, CaseType(action), member, reason, source=CaseSource.AUTOMOD,
			                                  duration=duration, evidence=self.hit.detail or None)
		except Cases.CaseNotSaved as e :
			done.problem = str(e)
		except CaseError as e :
			done.problem = str(e)
			return
		done.action = action
		if action != Action.WARN :
			_punished[(guild.id, member.id)] = (datetime.now(timezone.utc),
			                                    timedelta.max if action == Action.KICK else duration)

	def _was_punished(self, action: Action, duration: timedelta | None) -> bool :
		"""Whether this was sent before a timeout or kick that is at least as strong took hold. Someone who posts five bad
		messages in three seconds gets one timeout for it."""
		when, length = _punished.get((self.message.guild.id, self.message.author.id), (None, None))
		return when is not None and (self.message.edited_at or self.message.created_at) <= when \
			and action != Action.KICK and (duration or timedelta()) <= length

	def _store(self) -> None :
		case_id = self.done.case.case.id if self.done.case else None
		done = [self.done.action, *(min(loaded.action, Action.DELETE, key=SEVERITY.get) for loaded, _ in self.hits[1 :])]
		Infractions.record(self.message.guild.id, self.message.author.id, self.message.channel.id,
		                   [(loaded.id, loaded.rule.kind, action) for (loaded, _), action in zip(self.hits, done)], case_id)

	def _log(self) -> None :
		"""One entry per hit: the case's own, the rule's own, or the usual one."""
		entry = self.main.rule.entry(Seen.of(self.message), self.hit, self.done)
		if entry is None :
			if self.done.case and self.done.case.logged :
				return
			entry = entries.automod_hit(self.message.author.id, self.message.channel.id,
			                            [(loaded.rule.label, hit.detail) for loaded, hit in self.hits], self.done)
		LogRouter.post(self.message.guild, LogCategory.MODERATION, entry, carry_over=True)


def _tell(handled: Handled) -> None :
	for handler in _handlers :
		try :
			handler(handled)
		except Exception as e :
			logging.error(f"An automod hit handler failed: {type(e).__name__}", exc_info=True)


async def _delete(message: discord.Message) -> bool :
	"""Deletes the message, or the whole post if it just started one. True if it's gone."""
	channel = message.channel
	starts_post = message.id == channel.id and message.edited_at is None
	if starts_post :
		AuditLogs.logged_already(message.guild, channel.id)
	try :
		await (channel if starts_post else message).delete()
		return True
	except discord.NotFound :
		return True
	except discord.Forbidden :
		await _miss(message.guild, channel, "manage_threads" if starts_post else "manage_messages")
	except discord.HTTPException as e :
		logging.warning(f"Automod could not delete message {message.id}: {e.status}")
	return False


async def _delete_others(guild: discord.Guild, places: tuple[tuple[int, int], ...]) -> None :
	"""Deletes earlier messages of the same offence, with one request per channel."""
	channels = {}
	for channel_id, message_id in places :
		channels.setdefault(channel_id, []).append(discord.Object(message_id))
	for channel_id, messages in channels.items() :
		channel = guild.get_channel_or_thread(channel_id)
		if channel is None :
			continue
		try :
			await channel.delete_messages(messages[:100], reason="Automod")
		except discord.NotFound :
			pass
		except discord.Forbidden :
			await _miss(guild, channel, "manage_messages")
		except discord.HTTPException as e :
			logging.warning(f"Automod could not delete messages in {channel_id}: {e.status}")


async def _miss(guild: discord.Guild, channel, permission: str) -> None :
	await PermissionNotice.notify(guild, channel=channel, missing=[permission],
	                              purpose="remove messages that break your automod rules")


# == Texts that aren't messages ==

async def text_problem(member: discord.Member, text: str) -> str | None :
	"""Why the bot shouldn't post this text for the member, or None: it breaks one of the server's rules about words,
	invites or links. Such a text can end up in any channel, so a rule's exempt channels don't count here."""
	guild = member.guild
	if not text or not Modules.is_enabled(guild.id, Modules.AUTOMOD) :
		return None
	rules = [loaded for loaded in Rules.for_server(guild.id) if loaded.rule.checks_text and loaded.action != Action.LOG]
	if not rules or has_scope(member, AUTOMOD_EXEMPT) :
		return None
	seen, roles = Seen(text, guild=guild), _role_ids(member)
	for loaded in rules :
		if loaded.roles.isdisjoint(roles) and await _try(loaded, seen) :
			return loaded.rule.refusal
	return None


def word_problem(guild_id: int, text: str) -> str | None :
	"""Why the server's word rules don't allow this name, or None. For names everyone sees, so nobody is exempt."""
	if not Modules.is_enabled(guild_id, Modules.AUTOMOD) :
		return None
	for loaded in Rules.for_server(guild_id) :
		if loaded.rule.kind == "words" and loaded.action != Action.LOG and loaded.rule.check(Seen(text)) :
			return loaded.rule.refusal
	return None
