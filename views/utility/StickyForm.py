"""The form for a sticky message: a text, a saved embed or both, and link buttons on premium servers."""
from collections.abc import Awaitable, Callable

import discord

from classes.automation.common import MAX_NAME, Refused
from resources.configs.Limits import DISCORD_MESSAGE_LIMIT

# Receives the text, the embed's name and the buttons, and answers the interaction. Raises Refused.
Save = Callable[[discord.Interaction, str, str, str], Awaitable[None]]


class StickyForm(discord.ui.Modal, title="Sticky message") :
	"""Asks what to keep at the bottom. A refused answer can be corrected without typing it again."""

	def __init__(self, save: Save, text: str = "", embed: str = "", buttons: str = "", premium: bool = False) :
		super().__init__()
		self.save, self.premium = save, premium
		self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False,
		                                 max_length=DISCORD_MESSAGE_LIMIT, default=text or None)
		self.embed = discord.ui.TextInput(required=False, max_length=MAX_NAME, default=embed or None)
		self.buttons = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=3000,
		                                    default=buttons or None, placeholder="Rules | https://example.com/rules")
		self.add_item(discord.ui.Label(text="Text", description="It pings nobody.", component=self.text))
		self.add_item(discord.ui.Label(text="Saved embed", description="Its name, from /embed list. With or without a text.",
		                               component=self.embed))
		if premium :
			self.add_item(discord.ui.Label(text="Link buttons", description="One per line: Label | https://...",
			                               component=self.buttons))

	async def on_submit(self, interaction: discord.Interaction) :
		try :
			await self.save(interaction, self.text.value, self.embed.value, self.buttons.value if self.premium else "")
		except Refused as refused :
			await interaction.response.send_message(f"❌ {refused}", view=TryAgain(self), ephemeral=True)


class TryAgain(discord.ui.View) :
	"""A button that opens the form again, with what was typed."""

	def __init__(self, form: StickyForm) :
		super().__init__(timeout=900)
		self.form = form

	@discord.ui.button(label="Try again", style=discord.ButtonStyle.blurple)
	async def again(self, interaction: discord.Interaction, button: discord.ui.Button) :
		form = self.form
		await interaction.response.send_modal(StickyForm(form.save, form.text.value, form.embed.value, form.buttons.value,
		                                                 form.premium))
