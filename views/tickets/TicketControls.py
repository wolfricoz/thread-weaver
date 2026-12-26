"""The buttons on a ticket, and the forms they open (section 07, runbook item 07-3).

The buttons are discord.py dynamic items with the custom id `fm:ticket:<action>:<ticket id>`. main.py registers
TicketControl once at boot, so they keep working after a restart: the ticket's state is read from the database, never from
the message. What an action does is added once at import, by classes/tickets/Tickets.py:

	TicketControls.add_action("close", press_close)        # async (Interaction, Tickets) -> None, may raise Refused
"""
import logging
from collections.abc import Awaitable, Callable

import discord

from classes.automation.common import Refused
from classes.kernel import Modules
from classes.roles.RolePicks import say
from classes.standing import Levels
from database.database import Tickets
from database.transactions.TicketTransactions import TicketTransactions

TEMPLATE = r"fm:ticket:(?P<action>close|reopen|keep|claim|unclaim|reply|standing):(?P<ticket>[0-9]{1,18})"
MAX_REASON = 500

Action = Callable[[discord.Interaction, Tickets], Awaitable[None]]
_actions: dict[str, Action] = {}


def add_action(name: str, run: Action) -> None :
	"""Adding a name again replaces it."""
	_actions[name] = run


class TicketControl(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""A button on a ticket. Its custom id names the action and the ticket."""

	def __init__(self, button: discord.ui.Button, action: str, ticket_id: int) :
		super().__init__(button)
		self.action = action
		self.ticket_id = ticket_id

	@classmethod
	def make(cls, action: str, ticket_id: int, label: str, style: discord.ButtonStyle, emoji: str | None = None) :
		return cls(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"fm:ticket:{action}:{ticket_id}"),
		           action, ticket_id)

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(item, match["action"], int(match["ticket"]))

	async def callback(self, interaction: discord.Interaction) :
		try :
			ticket, guild = TicketTransactions().get(self.ticket_id), interaction.guild
			if ticket is None or guild is None or ticket.server_id != guild.id :
				raise Refused("I no longer have a record of this ticket.")
			if not Modules.is_enabled(guild.id, Modules.TICKETS) :
				raise Refused(str(Modules.ModuleDisabled(Modules.get(Modules.TICKETS))))
			await _actions[self.action](interaction, ticket)
		except Refused as refused :
			await say(interaction, str(refused))
		except discord.NotFound :  # too late: Discord already told the member that it failed
			logging.warning(f"A click on ticket {self.ticket_id} expired before it could be answered")
		except Exception as e :
			logging.error(f"Ticket {self.ticket_id} failed on {self.action}: {e}", exc_info=True)
			await say(interaction, "Something went wrong; the error has been logged.")


def _view(*buttons: TicketControl) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	for button in buttons :
		view.add_item(button)
	return view


def controls(ticket: Tickets) -> discord.ui.View :
	"""The buttons on an open ticket."""
	claim = TicketControl.make("claim", ticket.id, "Claim", discord.ButtonStyle.green, "🙋") if ticket.claimed_by is None \
		else TicketControl.make("unclaim", ticket.id, "Unclaim", discord.ButtonStyle.secondary, "↩️")
	reply = [TicketControl.make("reply", ticket.id, "Reply", discord.ButtonStyle.primary, "✉️")] \
		if ticket.source == "modmail" else []
	# Not the standing itself: the member can read their ticket. See views/moderation/StandingBlock.py.
	standing = [TicketControl.make("standing", ticket.id, "Standing", discord.ButtonStyle.secondary, "🛡️")] \
		if Levels.available(ticket.server_id) else []
	return _view(*reply, claim, TicketControl.make("close", ticket.id, "Close", discord.ButtonStyle.red, "🔒"), *standing)


def reopen_button(ticket: Tickets) -> discord.ui.View :
	return _view(TicketControl.make("reopen", ticket.id, "Reopen", discord.ButtonStyle.secondary, "🔓"))


def keep_button(ticket: Tickets) -> discord.ui.View :
	return _view(TicketControl.make("keep", ticket.id, "Keep open", discord.ButtonStyle.primary, "💬"))


class CloseModal(discord.ui.Modal) :
	"""Asks why a ticket closes."""

	def __init__(self, number: int, note: str, submitted: Callable[[discord.Interaction, str], Awaitable[None]]) :
		super().__init__(title=f"Close ticket #{number}")
		self.submitted = submitted
		self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=MAX_REASON)
		self.add_item(discord.ui.Label(text="Reason (optional)", description=note, component=self.reason))

	async def on_submit(self, interaction: discord.Interaction) :
		await self.submitted(interaction, self.reason.value)


class ConfirmPublic(discord.ui.View) :
	"""Comes with the warning that everyone can read a ticket, before anything is posted."""

	def __init__(self, go_on: Callable[[discord.Interaction], Awaitable[None]]) :
		super().__init__(timeout=900)
		self.go_on = go_on

	@discord.ui.button(label="Open a public ticket", style=discord.ButtonStyle.primary)
	async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) :
		try :
			await self.go_on(interaction)
		except Refused as refused :
			await say(interaction, str(refused))
