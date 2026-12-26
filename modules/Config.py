from datetime import datetime

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import GroupCog, Bot
from discord_py_utilities.messages import send_response

from classes import configsetup
from classes.kernel import ServerTime
from classes.kernel.ConfigData import ConfigData
from classes.kernel.config.utils import ConfigUtils
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogRouter
from classes.support.Transformers import TextChannelOption, ThreadParentOption
from database.transactions.ConfigTransactions import ConfigTransactions
from resources.configs.ConfigMapping import ConfigMapping, channels, roles, toggles
from project.data import BOT_NAME


class Config(GroupCog, name="config", description="Commands for configuring the bot") :

	def __init__(self, bot: Bot) :
		self.bot = bot

	pass
	@app_commands.command(name="channels", description=f"Configure the channels used by {BOT_NAME}!")
	@app_commands.choices(option=[
		Choice(name=confkey, value=confkey) for confkey in channels
	])
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def channel(self, interaction: discord.Interaction, option: Choice[str], channel: TextChannelOption) :
		"""
		Channel configuration for Community Weaver. This command allows you to set the channels used by the bot for various features. For example, you can set the channel where the bot will log automod actions.

		**Permissions:**
		- `Manage Server`
		"""
		if not channel.permissions_for(interaction.guild.me).send_messages :
			return await send_response(interaction, f"❌ I need the `Send Messages` permission in {channel.mention} to set it as the {option.value} channel.")
		if not channel.permissions_for(interaction.guild.me).view_channel :
			return await send_response(interaction, f"❌ I need the `Read Messages` permission in {channel.mention} to set it as the {option.value} channel.")
		ConfigData().add_key(interaction.guild.id, option.value.upper(), channel.id, overwrite=True)
		LogRouter.unblock(channel.id)
		Queue().add(ConfigUtils.log_change(interaction.guild, {option.value : channel.id}, user_name=interaction.user.mention))
		await send_response(interaction, f"Set {option.name} to {channel.mention}")
		return None

	@app_commands.command(name="roles", description=f"Configure the roles used by {BOT_NAME}!")
	@app_commands.choices(option=[
		Choice(name=confkey, value=confkey) for confkey in roles
	])
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def roles(self, interaction: discord.Interaction, option: Choice[str], role: discord.Role) :
		"""
		This command allows you to set the roles used by the bot for various features. For example, you can set the staff role that the bot will ping for thread updates or the role authorized to manage forum automod actions.

		**Permissions:**
		- `Manage Server`
		"""
		ConfigData().add_key(interaction.guild.id, option.value.upper(), role.id, overwrite=True)
		Queue().add(ConfigUtils.log_change(interaction.guild, {option.value : role.id}, user_name=interaction.user.mention))
		await send_response(interaction, f"Set {option.name} to {role.mention}")
		return None

	@app_commands.command(description="Allows you to enable or disable various features of the bot.")
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["enabled", "disabled"]],
	                      key=[Choice(name=x, value=x) for x in toggles])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def toggles(self, interaction: discord.Interaction, key: Choice[str], action: Choice[str]) :
		"""
        This command allows you to enable or disable various features of the bot.
        You can turn things on or off to best suit your server's needs.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		ConfigTransactions().toggle_add(interaction.guild.id, key.value, action.value.upper())
		Queue().add(
			ConfigUtils.log_change(interaction.guild, {key.value : action.value.upper()}, user_name=interaction.user.mention,
			                       ))
		return await send_response(interaction, f"{key.value} has been set to {action.value}", ephemeral=True)

	@app_commands.command(name="ignore", description=f"Make {BOT_NAME} fully ignore the threads in a channel.")
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["add", "remove", "list"]])
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def ignore(self, interaction: discord.Interaction, action: Choice[str], channel: ThreadParentOption | None = None) :
		"""
		Makes Community Weaver fully ignore the threads in a forum or text channel: no automod, no reminders, no thread pings, no automatic cleanup and no archive recovery. Use `add` or `remove` with a channel, or `list` to see which channels are ignored.

		**Permissions:**
		- `Manage Server`
		"""
		guild_id = interaction.guild.id
		key = ConfigMapping.IGNORED_CHANNELS

		if action.value == "list" :
			ignored = ConfigData().get_id_list(guild_id, key)
			if not ignored :
				return await send_response(interaction, "No channels are ignored.", ephemeral=True)
			return await send_response(interaction, "Threads in these channels are ignored:\n" + "\n".join(f"- <#{c}>" for c in sorted(ignored)), ephemeral=True)

		if channel is None :
			return await send_response(interaction, f"❌ Pick a channel to {action.value}.", ephemeral=True)

		if action.value == "add" :
			if not ConfigData().add_to_id_list(guild_id, key, channel.id) :
				return await send_response(interaction, f"{channel.mention} is already ignored.", ephemeral=True)
			message, change = f"Threads in {channel.mention} are now ignored.", f"added {channel.mention}"
		else :
			if not ConfigData().remove_from_id_list(guild_id, key, channel.id) :
				return await send_response(interaction, f"{channel.mention} isn't ignored.", ephemeral=True)
			message, change = f"Threads in {channel.mention} are no longer ignored.", f"removed {channel.mention}"

		Queue().add(ConfigUtils.log_change(interaction.guild, {key : change}, user_name=interaction.user.mention))
		return await send_response(interaction, message, ephemeral=True)

	@app_commands.command(name="permissioncheck", description="Check that I have the permissions and roles I need")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def permissioncheck(self, interaction: discord.Interaction) :
		"""
		Checks everything the modules that are on need: my permissions on the server and in the channels you picked, the roles
		I hand out, and settings that point to something that was deleted. You see what is wrong and how to fix it. Only you
		see the answer; problems in channels that you can't see yourself are only counted.

		It also lists the roles with dangerous permissions, such as Administrator or Manage Roles, and how many members have
		each.

		**Permissions:**
		- `Manage Server`
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		for embed in configsetup.embeds(configsetup.audit(interaction.guild, [interaction.user])) :
			await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=configsetup.NO_PINGS)

	@app_commands.command(name="timezone", description="Set the server's time zone, or see what it is")
	@app_commands.describe(zone="Type a city, such as Amsterdam (leave empty to see the time zone now)")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def timezone(self, interaction: discord.Interaction, zone: str | None = None) :
		"""
		Sets the server's time zone, for everything the bot does at a set time. Summer time is handled for you. Without a time zone, the bot uses UTC. Leave `zone` empty to see the time zone and the bot's clock.

		**Permissions:**
		- `Manage Server`
		"""
		guild = interaction.guild
		if zone is not None :
			name = ServerTime.set_zone(guild.id, zone)
			if name is None :
				return await send_response(interaction, "❌ I don't know that time zone. Type a city near you and pick one from the list, such as `Europe/Amsterdam`.", ephemeral=True)
			Queue().add(ConfigUtils.log_change(guild, {ConfigMapping.TIMEZONE : name}, user_name=interaction.user.mention))
		now = datetime.now(ServerTime.zone(guild.id))
		return await send_response(interaction, f"The server's time zone is {'now ' if zone else ''}**{ServerTime.zone_name(guild.id)}**. It's {now:%H:%M} there.", ephemeral=True)

	@timezone.autocomplete("zone")
	async def zone_menu(self, interaction: discord.Interaction, current: str) -> list[Choice[str]] :
		return [Choice(name=name, value=name) for name in ServerTime.search(current)]


async def setup(bot: Bot) :
	await bot.add_cog(
		Config(bot),
	)
