"""The form for a rule's settings: one field for each setting of its type."""
from collections.abc import Awaitable, Callable

import discord

from classes.automation.common import Refused
from classes.automod.rules import TYPES

# Receives what was typed per setting, and answers the interaction. Raises Refused if it can't be used.
Save = Callable[[discord.Interaction, dict[str, str]], Awaitable[None]]
MAX_LENGTH = 4000


class RuleForm(discord.ui.Modal) :
	"""Asks for a rule's settings. What is refused can be corrected without typing it again."""

	def __init__(self, kind: str, save: Save, typed: dict[str, str] | None = None) :
		super().__init__(title=TYPES[kind].label[:45])
		self.kind = kind
		self.save = save
		self.inputs = {}
		for field in TYPES[kind].fields :
			shown = field.show(field.default) if typed is None else typed.get(field.key, "")
			box = discord.ui.TextInput(style=discord.TextStyle.paragraph if field.long else discord.TextStyle.short,
			                           required=False, max_length=MAX_LENGTH if field.long else 10,
			                           default=shown[:MAX_LENGTH] or None)
			self.inputs[field.key] = box
			self.add_item(discord.ui.Label(text=field.label, description=field.help, component=box))

	@property
	def typed(self) -> dict[str, str] :
		return {key : box.value for key, box in self.inputs.items()}

	async def on_submit(self, interaction: discord.Interaction) :
		try :
			await self.save(interaction, self.typed)
		except Refused as refused :
			await interaction.response.send_message(f"❌ {refused}", view=TryAgain(self), ephemeral=True,
			                                        allowed_mentions=discord.AllowedMentions.none())


class TryAgain(discord.ui.View) :
	"""A button that opens the form again, with what was typed."""

	def __init__(self, form: RuleForm) :
		super().__init__(timeout=900)
		self.form = form

	@discord.ui.button(label="Try again", style=discord.ButtonStyle.blurple)
	async def again(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.send_modal(RuleForm(self.form.kind, self.form.save, self.form.typed))
