"""The Undo button under the message that staff mode is deleting a channel (runbook item 17-8).

A discord.py dynamic item, registered once in main.py, so it works in DMs and after a restart. Who may press it, and
whether there is still something to undo, is asked at the click (classes/staffmode/StrictMode.py).
"""
import discord

from classes.staffmode import Approvals, StrictMode
from classes.staffmode.Settings import StaffModeError
from database.transactions.StaffModeTransactions import StaffModeTransactions
from views.staffmode.ApprovalView import reply, server_of

TEMPLATE = r"fm:staffmode:undo:(?P<row>[0-9]{1,18})"
GONE = "This channel isn't waiting to be deleted any more."


class UndoDeleteButton(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""Keeps a channel that staff mode is deleting."""

	def __init__(self, row_id: int) :
		super().__init__(discord.ui.Button(label="Keep the channel", style=discord.ButtonStyle.primary,
		                                   custom_id=f"fm:staffmode:undo:{row_id}"))
		self.row_id = row_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(int(match["row"]))

	async def callback(self, interaction: discord.Interaction) :
		await interaction.response.defer(ephemeral=True, thinking=True)
		await reply(interaction, self._undo(interaction))

	async def _undo(self, interaction: discord.Interaction) -> str :
		row = StaffModeTransactions().hidden_row(self.row_id)
		if row is None :
			raise StaffModeError(GONE)
		guild = server_of(interaction, row.server_id)
		return await StrictMode.undo(guild, await Approvals.member_of(guild, interaction.user.id), row.id)


def undo_view(row_id: int) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	view.add_item(UndoDeleteButton(row_id))
	return view
