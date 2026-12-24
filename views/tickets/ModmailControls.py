"""The buttons and the server list that members get in their DMs, and the form behind Reply (section 07, item 07-8).

They are discord.py dynamic items, so they work after a restart; main.py registers them at boot:

	fm:modmail:end:<ticket id>      ends a conversation. It is on every message from staff, and shows which conversation a
	                                member replies to.
	fm:modmail:keep:<ticket id>     keeps a quiet conversation open
	fm:modmail:pick:<message id>    the list of servers that DM can go to

What they do is in classes/tickets/Modmail.py, which adds it at import with add_action().
"""
import logging
from collections.abc import Awaitable, Callable

import discord

from classes.automation.common import Refused
from classes.roles.RolePicks import say

MAX_REPLY = 1500  # leaves room to give the text back when it can't be sent
MAX_SERVERS = 25  # Discord's limit for a list

_actions: dict[str, Callable[..., Awaitable[None]]] = {}


def add_action(name: str, run: Callable[..., Awaitable[None]]) -> None :
	"""`run` gets the interaction and what the item is about. Adding a name again replaces it."""
	_actions[name] = run


async def _run(interaction: discord.Interaction, action: str, *about) -> None :
	try :
		await _actions[action](interaction, *about)
	except Refused as refused :
		await say(interaction, str(refused))
	except discord.NotFound :
		logging.warning(f"A click on modmail {action} expired before it could be answered")
	except Exception as e :
		logging.error(f"Modmail {action} failed: {type(e).__name__}", exc_info=True)
		await say(interaction, "Something went wrong; the error has been logged.")


class ModmailButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"fm:modmail:(?P<action>end|keep):(?P<ticket>[0-9]{1,18})") :
	"""A button in a member's DMs. Its custom id names the action and the ticket."""

	def __init__(self, button: discord.ui.Button, action: str, ticket_id: int) :
		super().__init__(button)
		self.action, self.ticket_id = action, ticket_id

	@classmethod
	def make(cls, action: str, ticket_id: int) :
		label, style = {"end" : ("End conversation", discord.ButtonStyle.secondary),
		                "keep" : ("Keep open", discord.ButtonStyle.primary)}[action]
		return cls(discord.ui.Button(label=label, style=style, custom_id=f"fm:modmail:{action}:{ticket_id}"), action, ticket_id)

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(item, match["action"], int(match["ticket"]))

	async def callback(self, interaction: discord.Interaction) :
		await _run(interaction, self.action, self.ticket_id)


class ServerPicker(discord.ui.DynamicItem[discord.ui.Select], template=r"fm:modmail:pick:(?P<message>[0-9]{1,20})") :
	"""The servers a member's DM can go to. Its custom id names the DM."""

	def __init__(self, select: discord.ui.Select, message_id: int) :
		super().__init__(select)
		self.message_id = message_id

	@classmethod
	def make(cls, message_id: int, guilds: list[discord.Guild]) :
		options = [discord.SelectOption(label=guild.name[:100], value=str(guild.id)) for guild in guilds[:MAX_SERVERS]]
		return cls(discord.ui.Select(placeholder="Pick a server", options=options, custom_id=f"fm:modmail:pick:{message_id}"),
		           message_id)

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match) :
		return cls(item, int(match["message"]))

	async def callback(self, interaction: discord.Interaction) :
		await _run(interaction, "pick", self.message_id, int(self.item.values[0]))


def ticket_button(action: str, ticket_id: int) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	view.add_item(ModmailButton.make(action, ticket_id))
	return view


def server_picker(message_id: int, guilds: list[discord.Guild]) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	view.add_item(ServerPicker.make(message_id, guilds))
	return view


def conversation_of(message: discord.Message | None) -> int | None :
	"""The ticket a message from the bot belongs to, from its button."""
	for row in getattr(message, "components", None) or [] :
		for part in getattr(row, "children", []) :
			if (custom_id := getattr(part, "custom_id", None) or "").startswith("fm:modmail:end:") :
				return int(custom_id.rsplit(":", 1)[1])
	return None


class ReplyModal(discord.ui.Modal) :
	"""Staff write what the member gets."""

	def __init__(self, number: int, note: str, submitted: Callable[[discord.Interaction, str], Awaitable[None]]) :
		super().__init__(title=f"Reply in ticket #{number}")
		self.submitted = submitted
		self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=MAX_REPLY)
		self.add_item(discord.ui.Label(text="Your reply", description=note, component=self.text))

	async def on_submit(self, interaction: discord.Interaction) :
		await self.submitted(interaction, self.text.value)
