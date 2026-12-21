"""The companion message: one bot message in each new forum post, carrying the post's buttons and notes.

Features add to it without editing this file, once at import:

    PostCompanion.add_section("similar", build_similar, order=20)        # async (CompanionContext) -> str | None
    PostCompanion.add_button("solve", "Mark solved", mark_solved,         # async (Interaction, ForumThreads) -> None
                             style=discord.ButtonStyle.green, show=lambda ctx: ctx.post.solved_at is None)

The message is only posted when at least one section or button has something to show. refresh(thread) rebuilds
it after the post's state changes (solved, reopened, handed over).

Buttons are discord.py dynamic items with the custom id `fm:post:<action>:<thread id>`. main.py registers
CompanionButton once at boot, so a button keeps working after a restart: the click is matched by its custom id
and the post's state is read from forum_threads, never from the message.
"""
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import discord
from discord_py_utilities.messages import fetch_message_or_none, send_message, send_response

from classes.kernel import Modules
from database.database import ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions

CUSTOM_ID = "fm:post:{action}:{thread_id}"
TEMPLATE = r"fm:post:(?P<action>[a-z_]{1,32}):(?P<thread>[0-9]{1,20})"


@dataclass(frozen=True)
class CompanionContext :
	"""What a section or a button's show() gets: the post's thread and its forum_threads row."""
	thread: discord.Thread
	post: ForumThreads


@dataclass(frozen=True)
class Section :
	name: str
	build: Callable[[CompanionContext], Awaitable[str | None]]
	order: int


@dataclass(frozen=True)
class ButtonSpec :
	action: str
	label: str
	callback: Callable[[discord.Interaction, ForumThreads], Awaitable[None]]
	style: discord.ButtonStyle
	emoji: str | None
	order: int
	show: Callable[[CompanionContext], bool] | None


_sections: dict[str, Section] = {}
_buttons: dict[str, ButtonSpec] = {}


def add_section(name: str, build: Callable[[CompanionContext], Awaitable[str | None]], order: int = 50) -> None :
	"""Adds a block of text, lowest order first. Adding a name again replaces it (safe on cog reload)."""
	_sections[name] = Section(name, build, order)


def add_button(action: str, label: str, callback: Callable[[discord.Interaction, ForumThreads], Awaitable[None]], *,
               style: discord.ButtonStyle = discord.ButtonStyle.secondary, emoji: str | None = None,
               order: int = 50, show: Callable[[CompanionContext], bool] | None = None) -> None :
	"""Adds a button, lowest order first; show() decides per post whether it appears (default: always)."""
	if not re.fullmatch(r"[a-z_]{1,32}", action) :
		raise ValueError(f"Bad action name: {action!r}")
	_buttons[action] = ButtonSpec(action, label, callback, style, emoji, order, show)


class CompanionButton(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""A companion-message button that survives restarts; its custom id names the action and the post."""

	def __init__(self, action: str, thread_id: int, label: str | None = None,
	             style: discord.ButtonStyle = discord.ButtonStyle.secondary, emoji: str | None = None) :
		super().__init__(discord.ui.Button(label=label or action, style=style, emoji=emoji,
		                                   custom_id=CUSTOM_ID.format(action=action, thread_id=thread_id)))
		self.action = action
		self.thread_id = thread_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(match["action"], int(match["thread"]), item.label, item.style, item.emoji)

	async def callback(self, interaction: discord.Interaction) :
		spec = _buttons.get(self.action)
		if spec is None :
			await send_response(interaction, "This button doesn't do anything any more.", ephemeral=True)
			return
		post = ForumThreadTransactions().get(self.thread_id)
		if post is None :
			await send_response(interaction, "The bot no longer tracks this post.", ephemeral=True)
			return
		if not Modules.is_enabled(post.server_id, Modules.FORUMS) :
			await send_response(interaction, str(Modules.ModuleDisabled(Modules.get(Modules.FORUMS))), ephemeral=True)
			return
		try :
			await spec.callback(interaction, post)
		except Exception as e :
			logging.error(f"Companion button {self.action} failed on post {self.thread_id}: {e}", exc_info=True)
			text = "Something went wrong; the error has been logged."
			# Once the click is answered, send_response() would post this in the channel for everyone.
			if interaction.response.is_done() :
				await interaction.followup.send(text, ephemeral=True)
			else :
				await send_response(interaction, text, ephemeral=True)


async def build(thread: discord.Thread, post: ForumThreads) -> tuple[str | None, discord.ui.View | None] :
	"""The companion's text and buttons for this post, or (None, None) when nothing has anything to show."""
	context = CompanionContext(thread, post)
	parts = []
	for section in sorted(_sections.values(), key=lambda s : s.order) :
		try :
			text = await section.build(context)
		except Exception as e :
			logging.error(f"Companion section {section.name} failed on post {thread.id}: {e}", exc_info=True)
			continue
		if text :
			parts.append(text)
	shown = [spec for spec in sorted(_buttons.values(), key=lambda b : b.order) if spec.show is None or spec.show(context)]
	view = None
	if shown :
		view = discord.ui.View(timeout=None)
		for spec in shown :
			view.add_item(CompanionButton(spec.action, thread.id, spec.label, spec.style, spec.emoji))
	if not parts and view is None :
		return None, None
	return "\n\n".join(parts) or None, view


async def start(thread: discord.Thread, owner_id: int) -> discord.Message | None :
	"""Tracks a new post and posts its companion message. Returns the message, or None if there was nothing to say."""
	post = ForumThreadTransactions().add(thread.id, thread.guild.id, thread.parent_id, owner_id)
	if post.companion_message_id :
		return None
	content, view = await build(thread, post)
	if content is None and view is None :
		return None
	message = await send_message(thread, content, view=view)
	if message :
		ForumThreadTransactions().update(thread.id, companion_message_id=message.id)
	return message


async def refresh(thread: discord.Thread) -> discord.Message | None :
	"""Rebuilds the companion message after the post's state changed; posts it if it was missing."""
	post = ForumThreadTransactions().get(thread.id)
	if post is None :
		return None
	content, view = await build(thread, post)
	message = await fetch_message_or_none(thread, post.companion_message_id) if post.companion_message_id else None
	if message is None :
		if content is None and view is None :
			return None
		message = await send_message(thread, content, view=view)
		if message :
			ForumThreadTransactions().update(thread.id, companion_message_id=message.id)
		return message
	if content is None and view is None :
		await message.delete()
		ForumThreadTransactions().update(thread.id, companion_message_id=None)
		return None
	await message.edit(content=content or " ", view=view)
	return message
