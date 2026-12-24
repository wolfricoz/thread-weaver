"""The button under an anti-nuke alert that gives someone their roles back (section 03, runbook item 03-8).

A discord.py dynamic item, registered once in main.py: the custom id names the row in antinuke_quarantine, so the button
keeps working after a restart. It also works in the owner's DMs, where Discord doesn't say which server it's about.
"""
import logging

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import RESTORE_ROLES, has_scope
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.safety import AntiNuke
from classes.safety.AntiNuke import AntiNukeError
from database.transactions.AntiNukeTransactions import AntiNukeTransactions

TEMPLATE = r"fm:quarantine:(?P<row>[0-9]{1,18})"


class RestoreButton(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""Gives the roles back that anti-nuke took."""

	def __init__(self, row_id: int) :
		super().__init__(discord.ui.Button(label="Not an attack: give the roles back", custom_id=f"fm:quarantine:{row_id}"))
		self.row_id = row_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(int(match["row"]))

	async def callback(self, interaction: discord.Interaction) :
		await interaction.response.defer(ephemeral=True, thinking=True)
		Queue().add(_answer(interaction, self.row_id), priority=2)


def quarantine_view(row_id: int) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	view.add_item(RestoreButton(row_id))
	return view


async def _answer(interaction: discord.Interaction, row_id: int) -> None :
	"""Runs in the queue."""
	try :
		text = await _restore(interaction, row_id)
	except AntiNukeError as refused :
		text = f"❌ {refused}"
	except SQLAlchemyError as e :
		logging.error(f"Anti-nuke: a quarantine can't be read: {type(e).__name__}")
		text = "❌ I couldn't read their roles right now. Try again in a moment."
	try :
		await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
	except DISCORD_ERRORS as e :
		logging.warning(f"Anti-nuke: a click couldn't be answered: {type(e).__name__}")


async def _restore(interaction: discord.Interaction, row_id: int) -> str :
	row = AntiNukeTransactions().get(row_id)
	if row is None :
		raise AntiNukeError("Their roles were given back already.")
	guild = interaction.client.get_guild(row.server_id)
	member = guild.get_member(interaction.user.id) if guild else None
	if member is None or not (member.id == guild.owner_id or has_scope(member, RESTORE_ROLES, interaction.channel)) :
		raise AntiNukeError("You can't do that. Ask the server owner.")
	return await AntiNuke.restore(guild, row.member_id, member)
