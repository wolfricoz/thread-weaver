"""The who-helped picker shown (only to the person) when a forum post is marked solved."""
import discord

from classes.discordcontrollers.forum import Solved
from database.transactions.ForumThreadTransactions import ForumThreadTransactions


class HelperSelect(discord.ui.View) :
	"""Pick who helped (optional), then mark the post solved."""

	def __init__(self, thread: discord.Thread, by: discord.Member) :
		super().__init__(timeout=300)
		self.thread = thread
		self.by = by
		self.helpers: list[discord.abc.User] = []

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		return interaction.user.id == self.by.id

	@discord.ui.select(cls=discord.ui.UserSelect, placeholder="Who helped? (optional, up to 10)", min_values=0,
	                   max_values=10)
	async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect) :
		self.helpers = list(select.values)
		await interaction.response.defer()

	@discord.ui.button(label="Mark solved", style=discord.ButtonStyle.green, emoji="✅")
	async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) :
		self.stop()
		# Solving makes several Discord calls, which can take longer than the 3 seconds a click may wait.
		await interaction.response.defer()
		post = ForumThreadTransactions().get(self.thread.id)
		if post is None :
			await interaction.edit_original_response(content="The bot no longer tracks this post.", view=None)
			return
		outcome = await Solved.solve(self.thread, post, self.by, self.helpers)
		text = "Marked solved." if outcome.done else ""
		await interaction.edit_original_response(content="\n".join([text, *outcome.notes]).strip() or "Done.", view=None)
