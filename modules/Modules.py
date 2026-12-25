"""/modules: list the bot's modules and switch them on or off for this server. Part of the core."""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response

from classes.kernel import Modules
from classes.kernel.Queue import Queue
from classes.kernel.config.utils import ConfigUtils
from classes.safety.Protected import why_not_off
from classes.utility import ChannelLocks


class ModuleSwitch(GroupCog, name="modules", description="Switch the bot's modules on or off for this server") :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="list", description="Shows which modules are on in this server")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def list_modules(self, interaction: discord.Interaction) :
		"""
		Shows every module and whether it is on in this server.

		**Permissions:**
		- `Manage Server`
		"""
		lines = []
		for module in Modules.REGISTRY.values() :
			state = "always on" if module.core else ("on" if Modules.is_enabled(interaction.guild.id, module.name) else "off")
			lines.append(f"**{module.label}** ({state}): {module.description}")
		await send_response(interaction, "\n".join(lines), ephemeral=True)

	@app_commands.command(name="switch", description="Switches a module on or off in this server")
	@app_commands.choices(module=[Choice(name=m.label, value=m.name) for m in Modules.switchable()],
	                      state=[Choice(name="on", value="on"), Choice(name="off", value="off")])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def switch(self, interaction: discord.Interaction, module: Choice[str], state: Choice[str]) :
		"""
		Switches a module on or off in this server. A module that is off keeps its settings: its commands
		answer that it is off, and it stops acting until it is switched back on.

		**Permissions:**
		- `Manage Server`
		"""
		if Modules.outside_beta(interaction.guild.id) :
			await send_response(interaction, f"❌ {Modules.NOT_IN_BETA}", ephemeral=True)
			return
		enabled = state.value == "on"
		if module.value == Modules.SAFETY and not enabled and (why := why_not_off(interaction.user)) :
			await send_response(interaction, f"❌ {why}", ephemeral=True)
			return
		if module.value == Modules.UTILITY and not enabled and (why := ChannelLocks.why_not_off(interaction.guild)) :
			await send_response(interaction, f"❌ {why}", ephemeral=True)
			return
		Modules.set_enabled(interaction.guild.id, module.value, enabled)
		Queue().add(ConfigUtils.log_change(interaction.guild, {Modules.get(module.value).key : state.value.upper()},
		                                   user_name=interaction.user.mention))
		await send_response(interaction, f"The **{module.name}** module is now {state.value} in this server.",
		                    ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(ModuleSwitch(bot))
