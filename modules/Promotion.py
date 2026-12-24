"""/promote and the "Promote post" right-click menu (section 02, premium)."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog
from discord_py_utilities.messages import send_response

from classes.discordcontrollers.forum import Promotion
from classes.kernel.Modules import FORUMS, ModuleCog
from classes.support.Transformers import ThreadParentOption
from views.forum.PromoteSelect import PromoteSelect


class PostPromotion(ModuleCog, Cog) :
	"""Show a forum post in another channel or forum."""
	module = FORUMS

	def __init__(self, bot: Bot) :
		self.bot = bot
		# discord.py doesn't collect right-click menus from a cog, so it's added and removed by hand.
		self.menu = app_commands.ContextMenu(name="Promote post", callback=self.promote_menu)
		self.menu.guild_only = True

	async def cog_load(self) :
		self.bot.tree.add_command(self.menu)

	async def cog_unload(self) :
		self.bot.tree.remove_command(self.menu.name, type=self.menu.type)

	@app_commands.command(name="promote", description="Premium: show this forum post in another channel or forum")
	@app_commands.describe(target="The channel (gets a summary) or forum (gets a new post)",
	                       comment="Something to add, for example why it's worth reading")
	@app_commands.guild_only()
	async def promote(self, interaction: discord.Interaction, target: ThreadParentOption,
	                  comment: app_commands.Range[str, 1, 500] | None = None) :
		"""
		Staff only, inside a forum post. A channel gets a summary with a link; a forum gets a new post that links back. The
		original post gets a note saying where it went. You need to be able to post in the target yourself. This is a
		premium feature.
		"""
		if why := Promotion.refusal(interaction.channel, interaction.user) :
			await send_response(interaction, why, ephemeral=True)
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		result = await Promotion.promote(interaction.channel, target, interaction.user, comment)
		await interaction.followup.send(result.message, ephemeral=True)

	async def promote_menu(self, interaction: discord.Interaction, message: discord.Message) :
		"""Right-click any message in the post; it's always the whole post that's promoted."""
		await self.interaction_check(interaction)  # discord.py doesn't run the cog's module check for menus
		if why := Promotion.refusal(interaction.channel, interaction.user) :
			await send_response(interaction, why, ephemeral=True)
			return
		await send_response(interaction, "Where should this post go? A channel gets a summary, a forum a new post.",
		                    view=PromoteSelect(interaction.channel), ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(PostPromotion(bot))
