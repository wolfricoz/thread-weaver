"""/userinfo, /serverinfo, /avatar and /roleinfo. The screens are in views/utility/InfoLayouts.py.

Only the person who asked sees the answer. That keeps channels clean, and /userinfo needs it: staff see the member's
standing there (views/moderation/StandingBlock.py).
"""
import discord
from discord import app_commands
from discord.ext.commands import Bot

from classes.kernel.Modules import ModuleCog, UTILITY
from views.moderation import StandingBlock
from views.utility import InfoLayouts


class InfoCommands(ModuleCog) :
	"""Look up members, roles, avatars and the server."""
	module = UTILITY

	def __init__(self, bot: Bot) :
		self.bot = bot

	@staticmethod
	async def _show(interaction: discord.Interaction, layout: discord.ui.LayoutView) -> None :
		await interaction.response.send_message(view=layout, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

	# The options are discord.User, which gives a Member for someone in the server and still takes someone who left.

	@app_commands.command(name="userinfo", description="Show when someone joined, their roles and more")
	@app_commands.describe(user="Who to look up (default: yourself)")
	@app_commands.guild_only()
	async def userinfo(self, interaction: discord.Interaction, user: discord.User | None = None) :
		"""
		Shows someone's name, ID, roles, and when they made their account and joined. Someone who isn't in the server can be looked up by ID. Only you see the answer.

		**Permissions:**
		- None, available to everyone.
		"""
		user = user or interaction.user
		if user.bot or not StandingBlock.may_see(interaction.user, interaction.guild, user.id, interaction.channel) :
			await self._show(interaction, InfoLayouts.user_info(user))
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		lines = await StandingBlock.standing_lines(interaction.user, interaction.guild, user.id, interaction.channel)
		block = [discord.ui.TextDisplay("\n".join(lines))] if lines else None
		await interaction.followup.send(view=InfoLayouts.user_info(user, block), ephemeral=True,
		                                allowed_mentions=discord.AllowedMentions.none())

	@app_commands.command(name="serverinfo", description="Show the server's owner, age, members, channels and boosts")
	@app_commands.guild_only()
	async def serverinfo(self, interaction: discord.Interaction) :
		"""
		Shows the server's owner, when it was made, and how many members, channels, roles and boosts it has. Only you see the answer.

		**Permissions:**
		- None, available to everyone.
		"""
		await self._show(interaction, InfoLayouts.server_info(interaction.guild))

	@app_commands.command(name="avatar", description="Show someone's avatar in full")
	@app_commands.describe(user="Whose avatar (default: yours)")
	@app_commands.guild_only()
	async def avatar(self, interaction: discord.Interaction, user: discord.User | None = None) :
		"""
		Shows someone's avatar in full, and their avatar for this server if they have one. Only you see the answer.

		**Permissions:**
		- None, available to everyone.
		"""
		await self._show(interaction, InfoLayouts.avatar(user or interaction.user))

	@app_commands.command(name="roleinfo", description="Show a role's members, colour and key permissions")
	@app_commands.describe(role="The role to look up")
	@app_commands.guild_only()
	async def roleinfo(self, interaction: discord.Interaction, role: discord.Role) :
		"""
		Shows a role's colour, position and key permissions, how many members have it, and who hands it out if Discord or a bot does. Only you see the answer.

		**Permissions:**
		- None, available to everyone.
		"""
		await self._show(interaction, InfoLayouts.role_info(role))


async def setup(bot: Bot) :
	await bot.add_cog(InfoCommands(bot))
