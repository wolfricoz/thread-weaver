"""/setup: guided setup, part of the core. The screens are views/setup/SetupLayout.py, the work classes/setup/Setup.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog

from views.setup.SetupLayout import open_setup
from views.v2.OnboardingLayout import OnboardingLayout


class SetupCommands(Cog) :
	"""Set the bot up step by step."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def cog_load(self) -> None :
		"""The buttons of welcome messages keep working after a restart."""
		self.bot.add_view(OnboardingLayout())

	@app_commands.command(name="setup", description="Set me up step by step: pick what you want, and I ask what I need")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def setup(self, interaction: discord.Interaction) :
		"""
		Pick a set of modules, or the modules you want:

		- **Forum community**: Forums, Automod and Logging
		- **Safety**: Moderation, Automod, Safety and Logging
		- **Everything**: every module

		You first see what your choice does. Then each module asks only what it needs, such as a channel for the logs; you can
		skip any page, or do it on the dashboard instead. At the end you set the server's time zone and see which permissions I
		still need. Only you see this.

		Nothing that deletes messages or punishes members is switched on without showing it to you first. I don't make channels
		or roles: you pick ones you have. You can run this again at any time; what is set already stays.

		Permissions:
		- Manage Server. Some questions need more: only the server owner is asked about staff roles, alerts and anti-nuke
		"""
		await open_setup(interaction)


async def setup(bot: Bot) :
	await bot.add_cog(SetupCommands(bot))
