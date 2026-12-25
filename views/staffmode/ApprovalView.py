"""The Approve and Deny buttons under a request for staff mode (runbook item 17-3).

Discord.py dynamic items, registered once in main.py: the custom id names the request, so the buttons keep working after a
restart, and in DMs. A button decides nothing by itself: classes/staffmode/Approvals.py checks everything at the click.
"""
import logging

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.staffmode import Approvals
from classes.staffmode.Settings import StaffModeError
from classes.templating import fit
from database.transactions.StaffModeTransactions import StaffModeTransactions

TEMPLATE = r"fm:staffmode:(?P<answer>approve|deny):(?P<row>[0-9]{1,18})"
GONE = "This request no longer exists."


async def reply(interaction: discord.Interaction, work) -> None :
	"""Answers a click privately with what `work` returns, or with why it was refused. Defer first."""
	try :
		text = await work
	except StaffModeError as refused :
		text = f"❌ {refused}"
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: a click couldn't be handled: {type(e).__name__}")
		text = "❌ I couldn't read or save that right now. Try again in a moment."
	try :
		await interaction.followup.send(fit(text), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
	except DISCORD_ERRORS as e :
		logging.warning(f"Staff mode: a click couldn't be answered: {type(e).__name__}")


def server_of(interaction: discord.Interaction, server_id: int) -> discord.Guild :
	"""The server a button is about. In a DM it comes from the row; in a server it has to be that one."""
	guild = interaction.client.get_guild(server_id)
	if guild is None or interaction.guild_id not in (None, server_id) :
		raise StaffModeError(GONE)
	return guild


class AnswerButton(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""Approves or denies one request for staff mode."""

	def __init__(self, row_id: int, approve: bool) :
		name, label = ("approve", "Approve") if approve else ("deny", "Deny")
		style = discord.ButtonStyle.success if approve else discord.ButtonStyle.danger
		super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"fm:staffmode:{name}:{row_id}"))
		self.row_id, self.approve = row_id, approve

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(int(match["row"]), match["answer"] == "approve")

	async def callback(self, interaction: discord.Interaction) :
		await interaction.response.defer(ephemeral=True, thinking=True)
		await reply(interaction, self._answer(interaction))

	async def _answer(self, interaction: discord.Interaction) -> str :
		row = StaffModeTransactions().get(self.row_id)
		if row is None :
			raise StaffModeError(GONE)
		guild = server_of(interaction, row.server_id)
		member = await Approvals.member_of(guild, interaction.user.id)
		return await Approvals.answer(guild, row.id, member, self.approve)


def approval_view(row_id: int) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	view.add_item(AnswerButton(row_id, True))
	view.add_item(AnswerButton(row_id, False))
	return view
