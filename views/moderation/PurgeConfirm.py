"""The dry run of /purge, with the button that carries it out. See classes/moderation/Purge.py."""
import logging

import discord

from classes.moderation import Purge
from classes.roles.RolePicks import say
from classes.templating import fit

# Discord lets the bot edit a private answer for 15 minutes.
TIMEOUT = 840
SILENT = discord.AllowedMentions.none()


def preview(found: Purge.Found, channel) -> str :
	"""What the staff member reads before anything is deleted."""
	total = len(found.targets)
	old = sum(target.is_old for target in found.targets)
	lines = [f"This will delete **{total}** message{'s' if total != 1 else ''} in {channel.mention}. "
	         f"Nothing has been deleted yet, and it can't be undone."]
	if old :
		lines.append(f"{old} of them {'are' if old != 1 else 'is'} older than 14 days and will be deleted one by one, which "
		             f"takes longer.")
	if found.stopped_early :
		lines.append(f"I only looked at the newest {Purge.SCAN} messages.")
	return fit("\n".join([*lines, "The newest ones:", *found.examples, "-# Pinned messages always stay."]))


class PurgeConfirm(discord.ui.View) :
	"""Confirm or cancel one purge."""

	def __init__(self, runner_id: int, channel, targets: list[Purge.Target], filters: Purge.Filters) :
		super().__init__(timeout=TIMEOUT)
		self.runner_id, self.channel, self.targets, self.filters = runner_id, channel, targets, filters

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		if interaction.user.id == self.runner_id :
			return True
		await say(interaction, "Only the person who ran this command can use this.")
		return False

	@discord.ui.button(label="Delete them", style=discord.ButtonStyle.red)
	async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button) :
		if self.is_finished() :  # a double click
			await interaction.response.defer()
			return
		self.stop()
		await interaction.response.edit_message(content="Deleting…", view=None)

		async def report(text: str) :
			await interaction.edit_original_response(content=text, allowed_mentions=SILENT)

		try :
			# Asked again: the staff member can have lost their access since the preview.
			if why := await Purge.refusal(interaction.user, self.channel) :
				await report(f"{why} Nothing was deleted.")
				return
			targets = await Purge.without_pins(self.channel, self.targets)
		except discord.HTTPException as e :
			logging.info(f"A purge in {interaction.guild.id} didn't start: {e.status}")
			await report("I can't read that channel any more, so nothing was deleted.")
			return
		Purge.Job(self.channel, targets, self.filters, interaction.user, report).start()

	@discord.ui.button(label="Cancel", style=discord.ButtonStyle.grey)
	async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button) :
		self.stop()
		await interaction.response.edit_message(content="Cancelled. Nothing was deleted.", view=None)
