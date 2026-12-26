import logging
from collections.abc import Callable
from enum import StrEnum
from typing import Literal

import discord
from Levenshtein import ratio
from discord import ForumChannel

from classes.kernel.AccessControl import AccessControl
from classes.kernel.Queue import Queue
from classes.kernel import StaffScopes
from classes.logging import AuditLogs
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import LogEntry
from classes.support.regex import first_match, stored_pattern
from classes.support.singleton import Singleton
from data.enums.PatternTypes import ForumPatterns
from database.transactions.ForumTransactions import ForumTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.v2.AutomodLayout import AutomodLayout


async def send_layout(destination, view: discord.ui.LayoutView) :
	"""Sends a components v2 layout. These messages may not carry a `content`
	field, so they cannot go through `send_message`, which always sends one."""
	if destination is None :
		return None
	try :
		# The layout quotes the post and names its author; neither may ping from the log channel.
		return await destination.send(view=view, allowed_mentions=discord.AllowedMentions.none())
	except discord.Forbidden :
		logging.warning(f"Missing permission to send automod layout to {destination}")
		return None


# How alike two posts must be for the duplicate check to block the new one. Similar-post suggestions
# (Similar.py) use the same similarity() with a lower bar.
DUPLICATE_THRESHOLD = 0.7


def similarity(a: str, b: str) -> float :
	"""Levenshtein ratio between two texts, 0 (nothing alike) to 1 (the same)."""
	return ratio(a, b)


class AutoModActions(StrEnum) :
	BLOCK = "BLOCK"
	WARN = "WARN"
	ALLOW = "ALLOW"  # staff bypass
	REQUIRED = "REQUIRED"  # Same as block; but provides a different message to the user, telling them what they need to include in their message for it to be allowed, this makes it easier to differentiate the message.
	SHORT = "SHORT"  # For messages that are too short, this provides a specific message to the user about the minimum character requirement.
	DUPLICATE = "DUPLICATE"  # For messages that are duplicates of previous messages in the thread, this provides a specific message to the user about not posting duplicate content.


# The actions that remove a message: the title of the notice, and what the log says after "Message by @member".
REMOVES = {
	AutoModActions.BLOCK     : ("Forbidden Content", "was blocked in `{thread}`"),
	AutoModActions.REQUIRED  : ("Missing Required Content", "did not meet the requirements in `{thread}`"),
	AutoModActions.SHORT     : ("Message Too Short",
	                            "was blocked in `{thread}` because it didn't meet the minimum requirements."),
	AutoModActions.DUPLICATE : ("Duplicate Message", "was blocked in `{thread}` because it was a duplicate"),
}


# TODO: write special documentation for the automod system, explaining how it works and how to set it up, as well as best practices for using it. This should be done after the initial implementation is complete, and should be updated as new features are added to the automod system.
class AutoMod(metaclass=Singleton) :
	_cache = {}

	messages = {

	}

	def __init__(self) :
		pass

	# == automod ==

	# future: Add a way for titles to be checked - not right now.

	async def run(self, message: discord.Message, report: Callable[[AutoModActions | None], None] | None = None) :
		"""Runs the forum's checks on a message and carries out the result; see check_action() for the answer. The automod
		engine calls it (classes/automod/rules/Forum.py). report gets the action that was decided on."""
		# check if we should activate the automoderation for this message, if not, return early to save resources.
		action: str | None = None
		reason = ""
		thread = message.channel
		forum = self.is_enabled(thread)
		if not forum or not thread :
			return
		if getattr(message, "webhook_id", None) :
			return  # only staff can set up a webhook, and it has no roles or permissions to look at
		premium_status = AccessControl().is_premium(forum.guild.id)


		action = self.is_staff(message.author, thread)
		# logging.info(f"staff check disabled")
		# check simple blacklist first, as this is the least resource intensive check, and if it hits, we can skip the more resource intensive regex checks.

		if not action :
			action, reason = self.check_min_length(message, forum)
		if not action :
			action, reason = self.check_blacklist(message, forum)
		# Blocks defined pattern
		if not action and premium_status :
			action, reason = self.check_patterns(message.content, forum, ForumPatterns.block)
		# sends a warning when detected, but allows the message to go through.
		if not action and premium_status :
			action, reason = self.check_patterns(message.content, forum, ForumPatterns.warn)
		# requires a pattern to be included in the message, if not, the message is blocked. Only checks the first message of the thread.
		if not action and premium_status and message.id == thread.id :
			action, reason = self.check_required_patterns(message.content, forum)
		if not action and premium_status:
			action, reason = await self.check_duplicate(message, thread, forum)
		# the final judgement
		if report is not None :
			report(action)
		return await self.check_action(message, thread, forum, action, reason)

	def is_enabled(self, channel: discord.ForumChannel | discord.Thread) -> bool | ForumChannel :
		"""This checks if the automoderation is enabled for the forum."""
		if isinstance(channel, discord.Thread) :
			channel = channel.parent
		if not isinstance(channel, discord.ForumChannel) :
			return False
		if channel.id not in self.fetch_cache(channel.guild.id) :
			return False
		return channel

	def check_min_length(self, message: discord.Message, forum: discord.ForumChannel) :
		"""This checks if the message meets the minimum length requirement."""
		min_chars = ForumTransactions().get(forum.id).minimum_characters
		if min_chars == 0 :
			return None, None
		if len(message.content) < min_chars :
			return AutoModActions.SHORT, f"Your message does not meet the minimum character requirement of {min_chars} characters."
		return None, None

	def check_blacklist(self, message: discord.Message, forum: discord.ForumChannel) -> tuple[Literal[
		AutoModActions.BLOCK], str] | tuple[None, None] :
		"""This checks if the message contains any blacklisted words."""
		blacklisted_words = ForumTransactions().get_patterns_by_type(forum.id, ForumPatterns.blacklist)
		for word in blacklisted_words :
			if word.pattern.lower() in message.content.lower() :
				logging.info(f"blacklisted word {word.pattern.lower()}")
				return AutoModActions.BLOCK, f"Your message contains a blacklisted word: `{word.pattern}`"
		return None, None

	def check_patterns(self, content: list[str, str], forum: discord.ForumChannel,
	                   pattern_type: ForumPatterns | str) -> None | tuple[Literal[AutoModActions.BLOCK], str] | tuple[
		Literal[AutoModActions.WARN], str] | tuple[None, None] :
		"""This checks all the patterns for the forum and returns the action that should be taken."""
		patterns = ForumTransactions().get_patterns_by_type(forum.id, pattern_type)
		result = first_match([pattern.pattern for pattern in patterns], content)
		if not result :
			return None, None
		if pattern_type == ForumPatterns.warn :
			return AutoModActions.WARN, f"This message triggered a content warning: `{result.group(0)}`, please check if the message breaks server policy."
		logging.info("blocking message")
		return AutoModActions.BLOCK, f"Your message contains content that is not allowed: `{result.group(0)}` "

	def check_required_patterns(self, content: str, forum: discord.ForumChannel) -> tuple[Literal[
		AutoModActions.REQUIRED], str] | tuple[None, None] :
		"""This checks all the required patterns for the forum and returns whether the message should be blocked or not, along with a message to the user about what they need to include in their message."""

		pattern_type = ForumPatterns.required
		patterns = ForumTransactions().get_patterns_by_type(forum.id, pattern_type)
		for pattern in patterns :
			regex = stored_pattern(pattern.pattern)
			if regex is None or regex.search(content) :
				continue
			return AutoModActions.REQUIRED, f"Your message is missing required content: `{regex.pattern}`"
		return None, None

	async def _delete_offending(self, message, thread, forum) :
		"""Delete the offending starter thread or message, notifying the server if
		the bot lacks the permission to do so."""
		try :
			if message.id == thread.id :
				AuditLogs.logged_already(thread.guild, thread.id)
				await thread.delete()
			else :
				await message.delete()
		except discord.Forbidden :
			# Lazy import to avoid a circular import at module load.
			from classes.support.PermissionNotice import PermissionNotice
			perm = "manage_threads" if message.id == thread.id else "manage_messages"
			logging.warning("AutoMod missing %s in %s (%s)", perm, forum.guild.name, forum.guild.id)
			await PermissionNotice.notify(forum.guild, channel=forum, missing=[perm],
			                              purpose="remove posts that break the forum's rules")

	async def check_action(self, message, thread, forum, action, reason="") :
		"""Carries out what a check decided. False if the message is removed, None for a warning that no log wants."""
		if action in REMOVES :
			rule_type, note = REMOVES[action]
			Queue().add(send_layout(message.author, AutomodLayout(rule_type=rule_type, reason=reason, title=thread.name,
			                                                      content=message.content)))
			self._log(message, thread, forum, rule_type, reason, note)
			await self._delete_offending(message, thread, forum)
			return False
		if action == AutoModActions.WARN :
			logged = self._log(message, thread, forum, "Content Warning", reason,
			                   "triggered a content warning in `{thread}` but was not blocked, please check if the message breaks server policy.",
			                   ConfigMapping.AUTOMOD_WARN_LOG)
			return True if logged else None
		if action not in (AutoModActions.ALLOW, None) :
			logging.warning(f"Action not recognized: {action}")
		return True

	@staticmethod
	def _log(message, thread, forum, rule_type: str, reason: str, note: str, own_channel: str | None = None) -> bool :
		"""Posts the hit to the moderation log. Returns whether the server wants it."""
		note = f"Message by {message.author.mention} {note.format(thread=thread.name)}"
		layout = AutomodLayout(rule_type=rule_type, reason=reason, title=thread.name, content=message.content, note=note)
		# No channel or member given: an ignore list never hides a hit.
		return LogRouter.post(forum.guild, LogCategory.MODERATION, LogEntry("", view=layout), carry_over=True,
		                      own_channel=own_channel)

	def is_staff(self, member: discord.Member, channel: discord.abc.GuildChannel | discord.Thread | None = None) -> str | None :
		"""Whether the member is forum staff here: by their staff group, or by Discord permission without groups."""
		if not hasattr(member, "guild_permissions") :
			return None  # they left before their message was checked
		return AutoModActions.ALLOW if StaffScopes.has_scope(member, StaffScopes.FORUM_STAFF, channel) else None

	async def check_duplicate(self, message, thread: discord.Thread, forum_channel: discord.ForumChannel) :
		"""This checks if the message is a duplicate of a previous message in the thread."""
		forum = ForumTransactions().get(forum_channel.id)
		if forum.duplicates :
			return None, None
		if message.id != thread.id :
			return None, None
		found = None
		originalmsg = message
		for a in forum_channel.threads :
			if found :
				break
			if a.id == thread.id :
				continue
			if a.owner == thread.owner :
				try :
					msg: discord.Message = await a.fetch_message(a.id)
					r = similarity(originalmsg.content, msg.content)
					if r >= DUPLICATE_THRESHOLD :
						found = msg
						break
				except discord.NotFound :
					continue
		async for x in forum_channel.archived_threads(limit=1000) :
			if found is not None :
				break
			if x.id == thread.id :
				continue
			if x.owner == thread.owner :
				try :
					msg: discord.Message = await x.fetch_message(x.id)
					r = similarity(originalmsg.content, msg.content)
					if r >= DUPLICATE_THRESHOLD :
						found = msg

						break
				except discord.NotFound :
					continue
		if found :
			return AutoModActions.DUPLICATE, f"Your message is similar to a previous message in this channel: {found.jump_url}"
		return None, None




	# == Cache functions ==

	def fetch_cache(self, guild_id: int) -> list[dict] :
		"""Fetches the cache for the guild, if it doesn't exist, it creates an empty cache."""

		if guild_id not in self._cache :
			forums = ForumTransactions().get_all(guild_id, id_only=True)
			self._cache[guild_id] = list(forums)
		return self._cache[guild_id]

	def clear_cache(self) :
		"""Clears the cache."""
		self._cache = {}
