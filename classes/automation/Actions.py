"""The action runner (section 06, runbook item 06-3): what the bot does with a message that set something off.

Autoresponders use Reply; the rule builder will use all of them.

	action = Reply("Hi {user}!", embed_id)
	check(guild, action)                      # when it's saved: raises Refused, with the reason for whoever saves it
	run(message, [action], {"ticket" : 5})    # when it goes off: queues each action and returns at once

The third argument adds a feature's own placeholders to the shared ones (classes/automation/context.py).

- Reply answers the message with a text, a saved embed or both. It pings at most the author, and only where the text
  says {user}. If the message was deleted in the meantime, nothing is posted.
- React adds an emoji, AddRole gives the author a role, Delete removes the message. With Delete in the list, Reply
  posts in the channel without quoting the message.
- AddRole asks automatic_role_problem() when it's saved and again when it runs: a role can become a staff role, or move
  above the bot, in between. It is then not given, and the moderation log says why. Whether the person who saves it
  could give that role themselves is up to the feature.
- Deleting uses the queue's high lane, everything else the normal one. Missing permissions are reported to staff by
  PermissionNotice.
"""
import logging
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.Embeds import by_name, saved_embed
from classes.automation.common import Refused
from classes.automation.context import member_context, member_mentions
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import role_not_given
from classes.permissions.Roles import automatic_role_problem
from classes.support.PermissionNotice import PermissionNotice
from classes.templating import fit, render
from resources.configs.Limits import DISCORD_MESSAGE_LIMIT


# The queue logs a failed task with its arguments, so what staff wrote stays out of the repr.
@dataclass(frozen=True)
class Reply :
	"""Answer with a text, a saved embed, or both."""
	text: str | None = field(default=None, repr=False)
	embed_id: int | None = None


@dataclass(frozen=True)
class React :
	"""Add an emoji to the message: a normal one, or one of the server's as <:name:id>."""
	emoji: str


@dataclass(frozen=True)
class AddRole :
	"""Give the author a role."""
	role_id: int


@dataclass(frozen=True)
class Delete :
	"""Delete the message."""


Action = Reply | React | AddRole | Delete


class _Values(dict) :
	"""Placeholder values, which can be things members wrote; hidden from the queue's log like Reply.text."""

	def __repr__(self) -> str :
		return f"<{len(self)} placeholders>"


# == Saving ==

def check(guild: discord.Guild, action: Action) -> None :
	"""Raises Refused if the action can't be saved."""
	match action :
		case Reply(text=text, embed_id=embed_id) :
			if not (text and text.strip()) and embed_id is None :
				raise Refused("Fill in a text, a saved embed, or both.")
			if text and len(text) > DISCORD_MESSAGE_LIMIT :
				raise Refused(f"The text can be at most {DISCORD_MESSAGE_LIMIT} characters; this is {len(text)}.")
			if embed_id is not None and saved_embed(guild.id, embed_id) is None :
				raise Refused("That saved embed doesn't exist.")
		case React(emoji=emoji) :
			if not _is_emoji(guild, emoji) :
				raise Refused("Pick a normal emoji, or one of this server's own.")
		case AddRole(role_id=role_id) :
			role = guild.get_role(role_id)
			if problem := "That role doesn't exist." if role is None else automatic_role_problem(role) :
				raise Refused(problem)


def typed_reply(guild: discord.Guild, text: str, embed_name: str) -> Reply :
	"""A checked Reply from what someone typed in the answer form (views/automation/AnswerModal.py)."""
	embed = by_name(guild.id, embed_name) if embed_name.strip() else None
	if embed_name.strip() and embed is None :
		raise Refused("There's no saved embed with that name. See `/embed list`.")
	action = Reply(text.strip() or None, embed.id if embed else None)
	check(guild, action)
	return action


def _is_emoji(guild: discord.Guild, text: str) -> bool :
	emoji = discord.PartialEmoji.from_str(text)
	if emoji.id is not None :
		return guild.get_emoji(emoji.id) is not None
	# Not a list of every emoji: Discord has the last word. This only stops words and plain characters.
	symbol = any(unicodedata.category(c) == "So" or c == "\ufe0f" for c in text)
	return symbol and len(text) <= 20 and not any(c.isspace() for c in text)


# == Running ==

def run(message: discord.Message, actions: Iterable[Action], context: Mapping | None = None) -> None :
	"""Queues the actions for this message. context adds to the shared placeholders."""
	actions = list(actions)
	quote = not any(isinstance(action, Delete) for action in actions)
	for action in actions :
		match action :
			case Delete() :
				Queue().add(_remove(message), priority=2)
			case Reply() :
				values = _Values({**member_context(message.author, message.guild), **(context or {})})
				Queue().add(_reply(message, action, values, quote))
			case React() :
				Queue().add(_react(message, action))
			case AddRole() :
				Queue().add(_add_role(message, action))
			case _ :
				raise TypeError(f"Not an action: {action!r}")


async def _can(message: discord.Message, permissions: list[str], purpose: str) -> bool :
	"""Whether the bot has these permissions where the message is. Staff are told if it doesn't."""
	missing = check_missing_channel_permissions(message.channel, permissions)
	if missing :
		await PermissionNotice.notify(message.guild, channel=message.channel, missing=missing, purpose=purpose)
	return not missing


async def _reply(message: discord.Message, action: Reply, values: Mapping, quote: bool) -> None :
	text = fit(render(action.text, values)).strip()
	embed = None if action.embed_id is None else saved_embed(message.guild.id, action.embed_id, values)
	if not text and embed is None :
		logging.info(f"Nothing left to answer {message.id} in {message.guild.id} with: the embed was deleted")
		return
	needed = ["view_channel",
	          "send_messages_in_threads" if isinstance(message.channel, discord.Thread) else "send_messages",
	          *(["embed_links"] if embed else []), *(["read_message_history"] if quote else [])]
	if not await _can(message, needed, "answer messages") :
		return
	try :
		await message.channel.send(text or None, embed=embed, reference=message.to_reference() if quote else None,
		                           allowed_mentions=member_mentions(message.author))
	except discord.HTTPException as e :
		if not (quote and e.status == 400 and "message_reference" in e.text) :
			raise
		logging.info(f"Message {message.id} was deleted before it could be answered")


async def _react(message: discord.Message, action: React) -> None :
	if not await _can(message, ["view_channel", "read_message_history", "add_reactions"], "react to messages") :
		return
	try :
		await message.add_reaction(action.emoji)
	except discord.HTTPException as e :
		# The author blocked the bot, or the emoji is gone. A deleted message is a NotFound, which the queue handles.
		if e.code not in (90001, 10014) :
			raise
		logging.info(f"Couldn't react to {message.id} in {message.guild.id}: {e.code}")


async def _add_role(message: discord.Message, action: AddRole) -> None :
	guild = message.guild
	member, role = guild.get_member(message.author.id), guild.get_role(action.role_id)
	if member is None or role in member.roles :
		return
	problem = "The role was deleted." if role is None else automatic_role_problem(role)
	if problem :
		LogRouter.post(guild, LogCategory.MODERATION, role_not_given(member, problem))
		return
	await member.add_roles(role, reason="Automation")


async def _remove(message: discord.Message) -> None :
	if message.author.id == message.guild.me.id or await _can(message, ["view_channel", "manage_messages"],
	                                                          "delete messages") :
		await message.delete()
