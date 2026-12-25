"""/ticket transcripts on: the terms for storing transcripts, with a button to accept them. Only whoever asked sees it. What is
in the text, and what accepting does, is in classes/tickets/TranscriptTerms.py and TranscriptSettings.switch_on()."""
import logging

import discord

from classes.automation.common import Refused
from classes.roles.RolePicks import say


class AcceptTerms(discord.ui.View) :
	"""Accept and switch on, or not."""

	def __init__(self, period: int, version: int) :
		super().__init__(timeout=840)  # Discord lets a private message be changed for 15 minutes
		# The version that is shown: if it changes meanwhile, the answer says so.
		self.period, self.version = period, version

	@discord.ui.button(label="Accept and switch on", style=discord.ButtonStyle.success)
	async def accept(self, interaction: discord.Interaction, button: discord.ui.Button) :
		from classes.tickets import TranscriptSettings
		self.stop()
		try :
			warning = TranscriptSettings.switch_on(interaction.user, self.period, self.version)
			answer = f"✅ Transcripts are on for new tickets.\n\n{TranscriptSettings.show(interaction.guild)}" + (f"\n\n⚠️ {warning}" if warning else "")
		except Refused as refused :
			answer = f"❌ {refused}"
		await interaction.response.edit_message(content=answer, view=None, allowed_mentions=discord.AllowedMentions.none())

	@discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
	async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) :
		self.stop()
		await interaction.response.edit_message(content="Nothing was changed.", view=None)

	async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None :
		logging.error(f"Accepting the terms for transcripts failed: {type(error).__name__}", exc_info=error)
		await say(interaction, "Something went wrong; the error has been logged.")
