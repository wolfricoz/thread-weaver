"""The buttons of /gdpr removal: ask for the removal, or cancel it. Both act on whoever presses them and nobody else."""
import discord

from classes.gdpr import Removal
from project.data import BOT_NAME


class _OwnView(discord.ui.View) :
	"""Buttons that only the member who ran the command can press."""

	def __init__(self, user_id: int) :
		# Discord lets a private message be changed for 15 minutes; running the command again gives new buttons.
		super().__init__(timeout=840)
		self.user_id = user_id

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		if interaction.user.id == self.user_id :
			return True
		await interaction.response.send_message("These buttons are someone else's. Use `/gdpr removal` yourself.",
		                                        ephemeral=True)
		return False


class RequestRemoval(_OwnView) :
	"""Asks for the removal."""

	@discord.ui.button(label="Delete my data", style=discord.ButtonStyle.danger)
	async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.defer()
		self.stop()
		when = await Removal.request(interaction.client, interaction.user)
		await interaction.edit_original_response(
			content=f"Your data will be deleted on or shortly after {when}. Until then you can cancel with "
			        f"`/gdpr removal`.\n-# If you keep using {BOT_NAME} after that date, it stores new data.", view=None)

	@discord.ui.button(label="Keep my data", style=discord.ButtonStyle.secondary)
	async def decline(self, interaction: discord.Interaction, button: discord.ui.Button) :
		self.stop()
		await interaction.response.edit_message(content="Nothing was changed.", view=None)

	async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None :
		await super().on_error(interaction, error, item)
		await interaction.followup.send("❌ Something went wrong. Use `/gdpr removal` again to see whether your data is "
		                                "due to be deleted.", ephemeral=True)


class CancelRemoval(_OwnView) :
	"""Cancels a removal that hasn't been carried out yet."""

	@discord.ui.button(label="Cancel the removal", style=discord.ButtonStyle.primary)
	async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.defer()
		self.stop()
		cancelled = await Removal.cancel(interaction.client, interaction.user)
		await interaction.edit_original_response(
			content="The removal is cancelled. Your data stays." if cancelled else
			"There is no removal to cancel any more.", view=None)

	on_error = RequestRemoval.on_error
