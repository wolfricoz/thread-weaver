"""What every /permissions view shares: who may click, and what happens when a click fails."""
import logging

import discord

from classes.permissions import Access


class RunnerOnly :
	"""Put this before View or LayoutView: only the person who ran the command may use it."""
	runner_id: int

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		"""Asked again on every click: the person can have lost their access since the command."""
		if interaction.user.id != self.runner_id :
			why = "Only the person who ran this command can use this."
		elif not Access.may_use(interaction) :
			why = "You can no longer change permissions here, so nothing was changed."
		else :
			return True
		await interaction.response.send_message(why, ephemeral=True)
		return False

	async def on_error(self, interaction: discord.Interaction, error: Exception, item, /) -> None :
		logging.error(f"A permission menu failed in {interaction.guild_id}: {error}", exc_info=error)
		text = "Something went wrong. Check the channels before you try again."
		try :
			if interaction.response.is_done() :
				await interaction.followup.send(text, ephemeral=True)
			else :
				await interaction.response.send_message(text, ephemeral=True)
		except discord.HTTPException as e :
			logging.info(f"Couldn't tell someone that a permission menu failed: {e}")
