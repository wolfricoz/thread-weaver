"""The channel picker behind the "Promote post" right-click menu."""
import discord

from classes.discordcontrollers.forum import Promotion


class PromoteSelect(discord.ui.View) :
	"""Pick the channel or forum to promote a post to."""

	def __init__(self, thread: discord.Thread) :
		super().__init__(timeout=300)
		self.thread = thread

	@discord.ui.select(cls=discord.ui.ChannelSelect, placeholder="Pick a channel or forum", channel_types=[
		discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.forum])
	async def pick(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) :
		self.stop()  # one promotion per menu, also on a double click
		await interaction.response.edit_message(content="Promoting…", view=None)
		# The picker returns a partial channel; get the real one.
		target = interaction.guild.get_channel(select.values[0].id)
		if not isinstance(target, (discord.TextChannel, discord.ForumChannel)) :
			await interaction.edit_original_response(content="I can't see that channel.")
			return
		result = await Promotion.promote(self.thread, target, interaction.user)
		await interaction.edit_original_response(content=result.message)
