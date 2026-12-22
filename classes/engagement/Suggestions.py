"""Suggestions: a forum where every new post is something members vote on (section 08, runbook item 08-2).

The server picks the forum with /suggestion setup (SUGGESTION_FORUM). Each new post there gets the Pending tag and a
message with ✅ and ❌ buttons (views/engagement/SuggestionVote.py). One vote per member, changeable while it's pending.

Staff decide with /suggestion approve, deny or implement. That swaps the status tag, posts the reason in the post, stops
the voting and tells the author in a DM. If the DM fails, only the staff member hears about it: the answer is in the post
anyway. A decided suggestion can still get another decision, such as Implemented after Approved.

The status tags are found by name: Pending, Approved, Denied and Implemented. A forum without them works too; the
status is also in the message with the buttons.

This doesn't need the Forums module. In a forum that is set up with `/forum add`, everything of that module (automod,
the buttons for the author, tag rules) works beside it: a post that automod removes never gets this far, or fails here
because the post is gone.
"""
import logging

import discord

from classes.discordcontrollers.forum.PostThreads import close_post
from classes.discordcontrollers.forum.Solved import MAX_TAGS
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.permissions.Roles import safe_name
from classes.support.PermissionNotice import PermissionNotice
from classes.templating import fit
from data.enums.Suggestions import SuggestionStatus
from database.database import Suggestions
from database.transactions.SuggestionTransactions import SuggestionTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.engagement import SuggestionVote

# What the bot needs in the forum.
PERMISSIONS = ["view_channel", "send_messages_in_threads", "read_message_history", "manage_threads"]
MAX_REASON = 1000
SILENT = discord.AllowedMentions.none()


class SuggestionError(Exception) :
	"""A decision that was refused. The message is for the staff member who asked."""


def forum_id(guild_id: int) -> int | None :
	"""The server's suggestions forum, or None."""
	value = str(ConfigData().get_guild(guild_id).get(ConfigMapping.SUGGESTION_FORUM) or "")
	return int(value) if value.isdecimal() else None


# == Tags ==

def status_tag(forum: discord.ForumChannel, status: SuggestionStatus) -> discord.ForumTag | None :
	return discord.utils.find(lambda tag : tag.name.strip().lower() == status.value, forum.available_tags)


def missing_tags(forum: discord.ForumChannel) -> list[SuggestionStatus] :
	return [status for status in SuggestionStatus if status_tag(forum, status) is None]


async def _set_tag(thread: discord.Thread, status: SuggestionStatus) -> str | None :
	"""Swaps the status tag. Returns what went wrong, for staff."""
	forum = thread.parent
	names = {s.value for s in SuggestionStatus}
	kept = [tag for tag in thread.applied_tags if tag.name.strip().lower() not in names]
	tag = status_tag(forum, status)
	if tag is not None and len(kept) < MAX_TAGS :
		kept.append(tag)
	if {t.id for t in kept} != {t.id for t in thread.applied_tags} :
		try :
			await thread.edit(applied_tags=kept, reason=f"Suggestion: {status.label}")
		except discord.NotFound :
			raise
		except discord.Forbidden :
			await PermissionNotice.notify(thread.guild, channel=forum, missing=["manage_threads"],
			                              purpose="tag suggestions with their status")
			return "I couldn't change the tag: I need Manage Threads."
		except discord.HTTPException as e :  # such as a forum that requires a tag, and there is none to give
			logging.info(f"Suggestion {thread.id}: the tag wasn't changed: {e.status}")
			return "Discord didn't let me change the tag."
	if tag is None :
		return f"This forum has no **{status.label}** tag. `/suggestion setup` can create it."
	return None if tag in kept else f"The post already has {MAX_TAGS} tags, so the {status.label} tag wasn't added."


# == A new post ==

def on_new_post(message: discord.Message) -> None :
	"""Called with the first message of every new thread and forum post."""
	thread = message.channel
	if message.author.bot or not Modules.is_enabled(thread.guild.id, Modules.ENGAGEMENT) :
		return
	if thread.parent_id is None or thread.parent_id != forum_id(thread.guild.id) or ConfigData().is_ignored(thread) :
		return
	Queue().add(start(thread, message.author.id))


async def start(thread: discord.Thread, author_id: int) -> None :
	"""Adds the buttons and the Pending tag to a new post, once."""
	row = SuggestionTransactions().add(thread.id, thread.guild.id, thread.parent_id, author_id)
	if row.vote_message_id :
		return
	try :
		content, view = SuggestionVote.render(row, 0, 0)
		message = await thread.send(content, view=view, allowed_mentions=SILENT)
		SuggestionTransactions().set_message(thread.id, message.id)
		await _set_tag(thread, SuggestionStatus.PENDING)
	except discord.NotFound :  # automod or its author removed the post
		SuggestionTransactions().delete(thread.id)
	except discord.Forbidden :
		await PermissionNotice.notify(thread.guild, channel=thread.parent, missing=["send_messages_in_threads"],
		                              purpose="let members vote on suggestions")


# == A decision ==

async def decide(thread: discord.Thread, status: SuggestionStatus, by: discord.Member, reason: str) -> list[str] :
	"""Carries out a decision. Returns notes for the staff member about what didn't work. Raises SuggestionError."""
	row = SuggestionTransactions().get(thread.id)
	if row is None :
		if thread.parent_id != forum_id(thread.guild.id) :
			raise SuggestionError("That post isn't a suggestion. Use this in a post in the suggestions forum.")
		# From before the forum was picked, or made while the bot was offline.
		row = SuggestionTransactions().add(thread.id, thread.guild.id, thread.parent_id, thread.owner_id or 0)
	if not SuggestionTransactions().decide(thread.id, status, by.id, reason) :
		raise SuggestionError(f"This suggestion is already marked **{status.label}**.")
	notes = []
	try :
		notes += await _show(thread, status, by, reason)
	except discord.Forbidden :
		notes.append("I couldn't post it in the suggestion: I need to see the post, send messages in it and manage threads.")
	except discord.HTTPException as e :
		logging.warning(f"Suggestion {thread.id} was decided, but not shown: {e.status}")
		notes.append("Discord didn't let me post it in the suggestion.")
	if note := await _tell_author(thread, row.author_id, status, by, reason) :
		notes.append(note)
	return notes


async def _show(thread: discord.Thread, status: SuggestionStatus, by: discord.Member, reason: str) -> list[str] :
	"""The tag, the reason and the vote message. A closed post is opened for that, and closed again."""
	closed = thread.archived
	if closed :
		await thread.edit(archived=False, reason="Suggestion: showing the decision")
	try :
		note = await _set_tag(thread, status)
		await thread.send(f"{status.emoji} **{status.label}** by {by.mention}\n{_quote(reason)}", allowed_mentions=SILENT)
		await refresh(thread)
	finally :
		if closed :
			await close_post(thread, "Suggestion: closed again after the decision")
	return [note] if note else []


def _quote(reason: str) -> str :
	return "\n".join(f"> {line}" for line in reason.splitlines())


async def refresh(thread: discord.Thread) -> None :
	"""Shows the current status and votes on the message with the buttons."""
	row = SuggestionTransactions().get(thread.id)
	if row is None or not row.vote_message_id :
		return
	content, view = SuggestionVote.render(row, *SuggestionTransactions().votes(thread.id))
	try :
		await thread.get_partial_message(row.vote_message_id).edit(content=content, view=view)
	except discord.NotFound :
		pass  # staff deleted it


async def _tell_author(thread: discord.Thread, author_id: int, status: SuggestionStatus, by: discord.Member,
                       reason: str) -> str | None :
	"""DMs the author. Returns why not, for staff only: never answer in public that someone's DMs are closed."""
	if author_id == by.id :
		return None
	guild = thread.guild
	text = (f"{status.emoji} Your suggestion **{safe_name(thread.name)}** in **{safe_name(guild.name)}** is now "
	        f"**{status.label}**.\n{_quote(reason)}\n{thread.jump_url}")
	try :
		author = guild.get_member(author_id) or (await guild.fetch_member(author_id) if author_id else None)
		if author is None or author.bot :
			return "The author wasn't told: I don't know who it is."
		await author.send(fit(text), allowed_mentions=SILENT)
	except discord.NotFound :
		return "The author wasn't told: they are no longer in this server."
	except discord.HTTPException as e :
		logging.info(f"Could not DM the author of suggestion {thread.id}: {e.status}")
		return "The author wasn't told: I can't send them a DM."
	return None
