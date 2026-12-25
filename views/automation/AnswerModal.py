"""The form for an answer: a text, a saved embed, or both. Autoresponders and tags use it."""
from collections.abc import Awaitable, Callable, Iterable

import discord

from classes.automation import Embeds
from classes.automation.common import MAX_NAME, Refused
from classes.automation.context import MESSAGE_PLACEHOLDERS
from resources.configs.Limits import DISCORD_MESSAGE_LIMIT

# Receives the text and the embed's name, and answers the interaction. Raises Refused if they can't be used.
Save = Callable[[discord.Interaction, str, str], Awaitable[None]]


def embed_name(guild_id: int, embed_id: int | None) -> str :
	"""The name to fill in for a stored embed ID; empty if there's none, or it's gone."""
	row = None if embed_id is None else Embeds.EmbedTransactions().get(guild_id, embed_id)
	return row.name if row else ""


class AnswerModal(discord.ui.Modal) :
	"""Asks for the text and the embed. A refused answer can be corrected without typing it again."""
	# `extra` are the names of the feature's own placeholders. `shared` is for a message that isn't about a member: which of
	# the shared ones it does have.

	def __init__(self, title: str, save: Save, text: str | None = None, embed: str = "",
	             extra: Iterable[str] = (), shared: Iterable[str] = tuple(MESSAGE_PLACEHOLDERS)) :
		super().__init__(title=title)
		self.save = save
		self.extra, self.shared = tuple(extra), tuple(shared)
		placeholders = ", ".join(f"{{{name}}}" for name in (*self.shared, *self.extra))
		self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False,
		                                 max_length=DISCORD_MESSAGE_LIMIT, default=text or None)
		self.embed = discord.ui.TextInput(required=False, max_length=MAX_NAME, default=embed or None)
		self.add_item(discord.ui.Label(text="Text", description=f"You can use {placeholders}", component=self.text))
		self.add_item(discord.ui.Label(text="Saved embed", description="Its name, from /embed list. With or without a text.",
		                               component=self.embed))

	async def on_submit(self, interaction: discord.Interaction) :
		try :
			await self.save(interaction, self.text.value, self.embed.value)
		except Refused as refused :
			await interaction.response.send_message(f"❌ {refused}", view=TryAgain(self), ephemeral=True)


class TryAgain(discord.ui.View) :
	"""A button that opens the form again, with what was typed."""

	def __init__(self, form: AnswerModal) :
		super().__init__(timeout=900)
		self.form = form

	@discord.ui.button(label="Try again", style=discord.ButtonStyle.blurple)
	async def again(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.send_modal(AnswerModal(self.form.title, self.form.save, self.form.text.value,
		                                                  self.form.embed.value, self.form.extra, self.form.shared))
