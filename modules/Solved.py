"""/solved and /reopen, and the Mark solved / Reopen buttons on each post's companion message (section 02)."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog
from discord_py_utilities.messages import send_response

from classes.discordcontrollers.forum import Solved
from classes.kernel import Scheduler
from classes.kernel.Modules import FORUMS, ModuleCog
from database.database import ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from views.forum import PostCompanion
from views.forum.HelperSelect import HelperSelect

NOT_A_POST = "Use this inside a forum post the bot tracks."


class SolvedPosts(ModuleCog, Cog) :
	"""Mark forum posts solved, credit who helped, and reopen them."""
	module = FORUMS

	def __init__(self, bot: Bot) :
		self.bot = bot
		Scheduler.register(Solved.CLOSE_KIND, lambda action : Solved.close_after_grace(bot, action))
		PostCompanion.add_button("solve", "Mark solved", self.start_solve, style=discord.ButtonStyle.green, emoji="✅",
		                         order=10, show=lambda context : context.post.solved_at is None)
		PostCompanion.add_button("reopen", "Reopen", self.reopen_post, emoji="🔄", order=10,
		                         show=lambda context : context.post.solved_at is not None)

	@app_commands.command(name="solved", description="Mark this forum post solved and credit who helped")
	@app_commands.guild_only()
	async def solved(self, interaction: discord.Interaction) :
		post = ForumThreadTransactions().get(interaction.channel_id)
		if post is None :
			await send_response(interaction, NOT_A_POST, ephemeral=True)
			return
		await self.start_solve(interaction, post)

	@app_commands.command(name="reopen", description="Reopen this solved forum post")
	@app_commands.guild_only()
	async def reopen(self, interaction: discord.Interaction) :
		post = ForumThreadTransactions().get(interaction.channel_id)
		if post is None :
			await send_response(interaction, NOT_A_POST, ephemeral=True)
			return
		await self.reopen_post(interaction, post)

	async def start_solve(self, interaction: discord.Interaction, post: ForumThreads) :
		if not Solved.can_mark(interaction.user, post, interaction.channel) :
			await send_response(interaction, "Only the post's author, staff and helpers can mark it solved.", ephemeral=True)
			return
		if post.solved_at is not None :
			await send_response(interaction, "This post is already marked solved.", ephemeral=True)
			return
		await send_response(interaction, "Who helped solve this? Pick them (or nobody), then press **Mark solved**.",
		                    view=HelperSelect(interaction.channel, interaction.user), ephemeral=True)

	async def reopen_post(self, interaction: discord.Interaction, post: ForumThreads) :
		if not Solved.can_reopen(interaction.user, post, interaction.channel) :
			await send_response(interaction, "Only the post's author and staff can reopen it.", ephemeral=True)
			return
		await interaction.response.defer(ephemeral=True)
		outcome = await Solved.reopen(interaction.channel, post, interaction.user)
		await interaction.followup.send("\n".join(["Reopened." if outcome.done else "", *outcome.notes]).strip(),
		                                ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(SolvedPosts(bot))
