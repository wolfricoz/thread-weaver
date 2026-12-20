"""The rename form and the hand-over picker behind the companion message's Rename and Hand over buttons."""
import discord
from discord_py_utilities.messages import send_response

from classes.discordcontrollers.forum import PostControls
from database.transactions.ForumThreadTransactions import ForumThreadTransactions


class RenameModal(discord.ui.Modal, title="Rename this post") :
	"""Asks for the post's new title."""

	new_title = discord.ui.TextInput(label="New title", max_length=PostControls.MAX_TITLE)

	def __init__(self, thread: discord.Thread) :
		super().__init__()
		self.thread = thread
		self.new_title.default = thread.name

	async def on_submit(self, interaction: discord.Interaction) :
		post = ForumThreadTransactions().get(self.thread.id)
		if post is None :
			await send_response(interaction, "The bot no longer tracks this post.", ephemeral=True)
			return
		result = await PostControls.rename(self.thread, post, interaction.user, self.new_title.value)
		await send_response(interaction, result.message, ephemeral=True)


class HandoverSelect(discord.ui.View) :
	"""Pick the member who should own the post from now on."""

	def __init__(self, thread: discord.Thread, by: discord.Member) :
		super().__init__(timeout=300)
		self.thread = thread
		self.by = by

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		return interaction.user.id == self.by.id

	@discord.ui.select(cls=discord.ui.UserSelect, placeholder="Hand this post over to…", min_values=1, max_values=1)
	async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect) :
		self.stop()
		post = ForumThreadTransactions().get(self.thread.id)
		if post is None :
			await send_response(interaction, "The bot no longer tracks this post.", ephemeral=True)
			return
		result = await PostControls.handover(self.thread, post, self.by, select.values[0])
		await interaction.response.edit_message(content=result.message, view=None)
