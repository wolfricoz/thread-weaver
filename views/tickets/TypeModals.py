"""The forms where staff write a ticket type's questions and its opening message."""
from collections.abc import Awaitable, Callable

import discord

from classes.automation.common import Refused
from classes.automation.context import MESSAGE_PLACEHOLDERS
from classes.roles.RolePicks import say
from classes.tickets.Panels import MAX_OPENING, MAX_QUESTION, MAX_QUESTIONS, OPTIONAL
from database.database import TicketTypes

TICKET_PLACEHOLDERS = {
	"ticket" : "The ticket's number",
}


class QuestionsModal(discord.ui.Modal) :
	"""One field per question; empty fields are left out."""

	def __init__(self, kind: TicketTypes, save: Callable[[discord.Interaction, list[str]], Awaitable[None]]) :
		super().__init__(title=f"Form: {kind.name}"[:45])
		self.save = save
		self.fields: list[discord.ui.TextInput] = []
		current = [question if required else f"{question} {OPTIONAL}" for question, required in kind.questions]
		for number in range(MAX_QUESTIONS) :
			field = discord.ui.TextInput(required=False, max_length=MAX_QUESTION + len(OPTIONAL) + 1,
			                             default=current[number] if number < len(current) else None)
			self.add_item(discord.ui.Label(text=f"Question {number + 1}", component=field, description=None if number else
			f"End a question with {OPTIONAL} if members can skip it."))
			self.fields.append(field)

	async def on_submit(self, interaction: discord.Interaction) :
		await self.save(interaction, [field.value for field in self.fields])


class OpeningModal(discord.ui.Modal) :
	"""The text a ticket opens with; empty for the default text."""

	def __init__(self, kind: TicketTypes, save: Callable[[discord.Interaction, str], Awaitable[None]]) :
		super().__init__(title=f"Message: {kind.name}"[:45])
		self.save = save
		names = ", ".join(f"{{{name}}}" for name in (*MESSAGE_PLACEHOLDERS, *TICKET_PLACEHOLDERS))
		self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=MAX_OPENING,
		                                 default=kind.opening_message)
		self.add_item(discord.ui.Label(text="Opening message", component=self.text, description=f"You can use {names}"))

	async def on_submit(self, interaction: discord.Interaction) :
		try :
			await self.save(interaction, self.text.value)
		except Refused as refused :
			await say(interaction, str(refused))
