"""/post: the post owner's own controls (rename, close, reopen, hand over) and staff locks, plus their buttons."""
from collections.abc import Awaitable

import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response

from classes.discordcontrollers.forum import PostControls
from classes.kernel.Modules import FORUMS, ModuleCog
from database.database import ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from views.forum import PostCompanion
from views.forum.PostControlViews import HandoverSelect, RenameModal

NOT_A_POST = "Use this inside a forum post the bot tracks."


class PostCommands(ModuleCog, GroupCog, name="post", description="Manage your own forum post") :
	"""Manage your own forum post: rename, close, reopen or hand it over."""
	module = FORUMS

	def __init__(self, bot: Bot) :
		self.bot = bot
		PostCompanion.add_button("close", "Close", self.close_button, emoji="🔒", order=30,
		                         show=lambda context : context.post.solved_at is None)
		PostCompanion.add_button("rename", "Rename", self.rename_button, emoji="✏️", order=40)
		PostCompanion.add_button("handover", "Hand over", self.handover_button, emoji="🤝", order=50)

	async def _post(self, interaction: discord.Interaction) -> ForumThreads | None :
		post = ForumThreadTransactions().get(interaction.channel_id)
		if post is None :
			await send_response(interaction, NOT_A_POST, ephemeral=True)
		return post

	async def _run(self, interaction: discord.Interaction, action: Awaitable[PostControls.Result]) :
		"""Runs the action and replies privately. Defers first: an action makes several Discord calls, which can
		take longer than the 3 seconds an interaction may wait."""
		await interaction.response.defer(ephemeral=True, thinking=True)
		result = await action
		await interaction.followup.send(result.message, ephemeral=True)

	@app_commands.command(name="rename", description="Rename this forum post")
	@app_commands.describe(title="The new title")
	async def rename(self, interaction: discord.Interaction, title: app_commands.Range[str, 1, PostControls.MAX_TITLE]) :
		if post := await self._post(interaction) :
			await self._run(interaction, PostControls.rename(interaction.channel, post, interaction.user, title))

	@app_commands.command(name="close", description="Close this forum post")
	async def close(self, interaction: discord.Interaction) :
		if post := await self._post(interaction) :
			await self._run(interaction, PostControls.close(interaction.channel, post, interaction.user))

	@app_commands.command(name="reopen", description="Reopen this forum post (also undoes Solved)")
	async def reopen(self, interaction: discord.Interaction) :
		if post := await self._post(interaction) :
			await self._run(interaction, PostControls.reopen(interaction.channel, post, interaction.user))

	@app_commands.command(name="handover", description="Hand this forum post over to another member")
	@app_commands.describe(member="Who should own the post from now on")
	async def handover(self, interaction: discord.Interaction, member: discord.Member) :
		if post := await self._post(interaction) :
			await self._run(interaction, PostControls.handover(interaction.channel, post, interaction.user, member))

	@app_commands.command(name="lock", description="Staff: lock this forum post")
	async def lock(self, interaction: discord.Interaction) :
		if post := await self._post(interaction) :
			await self._run(interaction, PostControls.lock(interaction.channel, post, interaction.user, True))

	@app_commands.command(name="unlock", description="Staff: unlock this forum post")
	async def unlock(self, interaction: discord.Interaction) :
		if post := await self._post(interaction) :
			await self._run(interaction, PostControls.lock(interaction.channel, post, interaction.user, False))

	async def close_button(self, interaction: discord.Interaction, post: ForumThreads) :
		await self._run(interaction, PostControls.close(interaction.channel, post, interaction.user))

	async def rename_button(self, interaction: discord.Interaction, post: ForumThreads) :
		if not PostControls.can_control(interaction.user, post, interaction.channel) :
			await send_response(interaction, PostControls._refused("rename").message, ephemeral=True)
			return
		await interaction.response.send_modal(RenameModal(interaction.channel))

	async def handover_button(self, interaction: discord.Interaction, post: ForumThreads) :
		if not PostControls.can_control(interaction.user, post, interaction.channel) :
			await send_response(interaction, PostControls._refused("hand over").message, ephemeral=True)
			return
		await send_response(interaction, "Who should own this post from now on?",
		                    view=HandoverSelect(interaction.channel, interaction.user), ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(PostCommands(bot))
