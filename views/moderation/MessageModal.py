"""The form behind /case message: the text a member gets when they are warned, timed out or kicked."""
from collections.abc import Awaitable, Callable

import discord


class MessageModal(discord.ui.Modal, title="Message to the member") :
	"""One text field with the current message; hands the new one to submitted()."""

	def __init__(self, current: str, placeholders: list[str], max_length: int,
	             submitted: Callable[[discord.Interaction, str], Awaitable[None]]) :
		super().__init__()
		self.submitted = submitted
		self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, default=current,
		                                 max_length=max_length)
		self.add_item(discord.ui.Label(text="Text (empty: the default text)",
		                               description=" ".join(f"{{{name}}}" for name in placeholders)[:100],
		                               component=self.text))

	async def on_submit(self, interaction: discord.Interaction) :
		await self.submitted(interaction, self.text.value.strip())
