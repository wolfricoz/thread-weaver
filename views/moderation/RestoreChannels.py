"""Restoring deleted channels (runbook item 11-5): the button under an anti-nuke alert, and what it shares with
/snapshot restore. Whoever asks first sees what would come back, and confirms.

The button is a discord.py dynamic item, registered once in main.py: the custom id names the server and the snapshot, so it
keeps working after a restart, and in the owner's DMs.
"""
import logging

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.StaffScopes import RESTORE_CHANNELS, has_scope
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Roles import safe_name
from classes.safety import ChannelRestore, ServerSnapshots
from classes.safety.ChannelRestore import RestoreError
from classes.safety.Snapshots import Snapshot
from classes.support.PermissionNotice import humanize_permission
from classes.templating import fit

TEMPLATE = r"fm:channels:(?P<guild>[0-9]{1,20}):(?P<snapshot>[0-9]{1,18})"
SILENT = discord.AllowedMentions.none()
# Discord lets the bot edit a private answer for 15 minutes.
TIMEOUT = 840
SHOWN = 25
NOT_YOU = "You can't do that. Ask an Administrator."


def may_restore(interaction: discord.Interaction, guild: discord.Guild | None) -> bool :
	"""In a DM, Discord doesn't say who someone is on the server."""
	member = guild.get_member(interaction.user.id) if guild else None
	return member is not None and (member.id == guild.owner_id or has_scope(member, RESTORE_CHANNELS, interaction.channel))


class RestoreChannelsButton(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""Offers to bring deleted channels back."""

	def __init__(self, guild_id: int, snapshot_id: int) :
		super().__init__(discord.ui.Button(label="Restore deleted channels", custom_id=f"fm:channels:{guild_id}:{snapshot_id}"))
		self.guild_id, self.snapshot_id = guild_id, snapshot_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(int(match["guild"]), int(match["snapshot"]))

	async def callback(self, interaction: discord.Interaction) :
		await interaction.response.defer(ephemeral=True, thinking=True)
		guild = interaction.client.get_guild(self.guild_id)
		try :
			if not may_restore(interaction, guild) :
				raise RestoreError(NOT_YOU)
			snapshot = ServerSnapshots.read(guild, self.snapshot_id)
			if snapshot is None :
				raise RestoreError("This copy of the channels is gone: I keep them for 7 days.")
			await propose(interaction, guild, snapshot)
		except RestoreError as refused :
			await _say(interaction, f"❌ {refused}")
		except SQLAlchemyError as e :
			logging.error(f"Snapshots: a snapshot of {self.guild_id} can't be read: {type(e).__name__}")
			await _say(interaction, "❌ I couldn't read the saved channels right now. Try again in a moment.")


async def _say(interaction: discord.Interaction, text: str) -> None :
	await interaction.followup.send(fit(text), ephemeral=True, allowed_mentions=SILENT)


async def propose(interaction: discord.Interaction, guild: discord.Guild, snapshot: Snapshot) -> None :
	"""Shows what would come back, with a button to do it. Defer the interaction first. Raises RestoreError."""
	if why := ChannelRestore.refusal(guild) :
		raise RestoreError(why)
	gone = ServerSnapshots.deleted(guild, snapshot)
	if not gone :
		raise RestoreError("Every channel in this copy is still there, or is back already.")
	await interaction.followup.send(fit(preview(guild, snapshot, gone)), ephemeral=True, allowed_mentions=SILENT,
	                                view=ConfirmRestore(interaction.user.id, guild, snapshot))


def preview(guild: discord.Guild, snapshot: Snapshot, gone: list[dict]) -> str :
	lines = [f"**{len(gone)} deleted channel{'' if len(gone) == 1 else 's'}** in the copy of "
	         f"{discord.utils.format_dt(snapshot.taken_at, 'f')}:"]
	for saved in gone[:SHOWN] :
		category = snapshot.channels.get(saved["category"]) if saved["category"] else None
		is_category = saved["type"] == discord.ChannelType.category.value
		lines.append(f"- {'Category ' if is_category else ''}**{safe_name(saved['name'])}**"
		             + (f" in {safe_name(category['name'])}" if category else ""))
	if len(gone) > SHOWN :
		lines.append(f"- … and {len(gone) - SHOWN} more")
	blocked = [names for saved in gone if (names := ChannelRestore.fitted(guild, snapshot, saved["id"])[1])]
	if blocked :
		names = ", ".join(f"**{humanize_permission(name)}**" for name in sorted({name for names in blocked for name in names}))
		lines.append(f"⚠️ {len(blocked)} of them can't come back yet, because they deny something that I'm not allowed to do "
		             f"myself: {names}. Give my role that first.")
	lines.append("Nothing has happened yet. I'll make them again with their permissions, settings and forum tags, but without "
	             "their messages. Existing channels stay as they are. Did staff delete one of these on purpose? Then delete it "
	             "again afterwards.")
	return "\n".join(lines)


class ConfirmRestore(discord.ui.View) :
	"""Confirm or cancel one restore."""

	def __init__(self, runner_id: int, guild: discord.Guild, snapshot: Snapshot) :
		super().__init__(timeout=TIMEOUT)
		self.runner_id, self.guild, self.snapshot = runner_id, guild, snapshot

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		"""Asked again on the click: the person can have lost their access since."""
		if interaction.user.id == self.runner_id and may_restore(interaction, self.guild) :
			return True
		await interaction.response.send_message(NOT_YOU, ephemeral=True)
		return False

	@discord.ui.button(label="Restore", style=discord.ButtonStyle.green)
	async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button) :
		if self.is_finished() :  # a double click
			await interaction.response.defer()
			return
		self.stop()
		await interaction.response.edit_message(content="Restoring the channels… With many channels this takes a few minutes. "
		                                                "The moderation log gets the result too.", view=None)
		try :
			text = (await ChannelRestore.restore(self.guild, self.snapshot, interaction.user.id)).text
		except RestoreError as refused :
			text = f"❌ {refused}"
		try :
			await interaction.edit_original_response(content=fit(text), allowed_mentions=SILENT)
		except DISCORD_ERRORS as e :
			logging.info(f"Snapshots: the result of a restore couldn't be shown: {type(e).__name__}")

	@discord.ui.button(label="Cancel", style=discord.ButtonStyle.grey)
	async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button) :
		self.stop()
		await interaction.response.edit_message(content="Cancelled. Nothing was restored.", view=None)
