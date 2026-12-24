"""The dry run and the confirm button behind every /permissions command that changes channels.

	await interaction.response.defer(ephemeral=True, thinking=True)
	await propose(interaction, PermissionWriter(...))

propose() refuses what the person or the bot may not do and channels that are locked (panic mode, a raid, a lock), shows the writer's preview, and starts the change only when the
person who ran the command confirms. Everything is checked again at that moment.
"""
from collections.abc import Callable, Iterable

import discord

from classes.permissions import Access
from classes.permissions.Writer import ChangeRefused, Outcome, PermissionWriter, report_problems
from classes.safety import Lockdown
from classes.templating import fit
from database.exceptions.CommitError import CommitError
from views.permissions.RunnerOnly import RunnerOnly

# Discord lets the bot edit a private answer for 15 minutes.
TIMEOUT = 840
EMBED_LIMIT = 4096
SILENT = discord.AllowedMentions.none()


async def propose(interaction: discord.Interaction, writer: PermissionWriter, notes: Iterable[str] = (),
                  recheck: Callable[[], str | None] | None = None,
                  done: Callable[[Outcome], None] | None = None) -> None :
	"""Shows what the change would do, with buttons to confirm or cancel. Defer the interaction first.

	notes: lines for under the preview. recheck: asked on confirm, returns why the change may no longer be made.
	done: called with the outcome when the change is finished.
	"""
	preview = writer.preview()
	if why := _refusal(interaction.user, writer) :
		await interaction.followup.send(fit(why), ephemeral=True, allowed_mentions=SILENT)
		return
	if problems := writer.problems() :
		await report_problems(interaction.guild, problems, interaction)
		return
	text = "\n".join([f"**{writer.summary}**", preview.text, *notes])
	embed = discord.Embed(description=fit(text, EMBED_LIMIT), colour=discord.Colour.purple())
	if not preview.channels :
		await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=SILENT)
		return
	await interaction.followup.send("Nothing has changed yet. You can undo the change for 7 days with `/permissions undo`.",
	                                embed=embed, view=ConfirmChange(interaction.user.id, writer, recheck, done),
	                                ephemeral=True, allowed_mentions=SILENT)


def _refusal(member: discord.Member, writer: PermissionWriter) -> str | None :
	"""Why this change may not be made now, or None."""
	return Access.refusal(member, writer) \
		or Lockdown.refusal(writer.guild.id, writer.channels + writer.followers())


class ConfirmChange(RunnerOnly, discord.ui.View) :
	"""Confirm or cancel one planned permission change."""

	def __init__(self, runner_id: int, writer: PermissionWriter, recheck: Callable[[], str | None] | None = None,
	             done: Callable[[Outcome], None] | None = None) :
		super().__init__(timeout=TIMEOUT)
		self.runner_id = runner_id
		self.writer = writer
		self.recheck = recheck
		self.done = done

	@discord.ui.button(label="Confirm", style=discord.ButtonStyle.green)
	async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button) :
		if self.is_finished() :  # a double click
			await interaction.response.defer()
			return
		self.stop()
		why = (self.recheck() if self.recheck else None) or _refusal(interaction.user, self.writer)
		if why :
			await interaction.response.edit_message(content=fit(why), embed=None, view=None, allowed_mentions=SILENT)
			return
		await interaction.response.edit_message(content="Changing permissions…", view=None)

		async def show(text: str) :
			await interaction.edit_original_response(content=fit(text), allowed_mentions=SILENT)

		try :
			job = self.writer.start(progress=show)
		except ChangeRefused as refused :
			await show("Nothing was changed.")
			await report_problems(interaction.guild, refused.problems, interaction)
			return
		except CommitError :
			await show("The state before the change couldn't be saved, so nothing was changed. Try again later.")
			return
		outcome = await job.wait()
		if self.done :
			self.done(outcome)

	@discord.ui.button(label="Cancel", style=discord.ButtonStyle.grey)
	async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button) :
		self.stop()
		await interaction.response.edit_message(content="Cancelled. Nothing was changed.", embed=None, view=None)
