"""The form behind the companion message's Fill in the form button."""
from collections.abc import Awaitable, Callable

import discord

LABEL_LIMIT = 45  # Discord's limit for a field's label; its description may have 100 characters
MAX_ANSWER = 1000  # five of these, with their questions, still fit in one embed (6000 characters)


class TemplateModal(discord.ui.Modal, title="Fill in the form") :
	"""One text field per question; hands the answers to submitted() in the same order."""

	def __init__(self, questions: list[tuple[str, bool]],
	             submitted: Callable[[discord.Interaction, list[str]], Awaitable[None]]) :
		super().__init__()
		self.submitted = submitted
		self.fields: list[discord.ui.TextInput] = []
		for number, (question, required) in enumerate(questions, start=1) :
			field = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=required, max_length=MAX_ANSWER)
			short = len(question) <= LABEL_LIMIT
			self.add_item(discord.ui.Label(text=question if short else f"Question {number}",
			                               description=None if short else question, component=field))
			self.fields.append(field)

	async def on_submit(self, interaction: discord.Interaction) :
		await self.submitted(interaction, [field.value.strip() for field in self.fields])
