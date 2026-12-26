"""/logging: where the server's logs go, and what is left out of them. The logs themselves are posted through
classes/logging/LogRouter.py.

The cog isn't called Logging: that is the bot's own error log (modules/logs.py).
"""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response

from classes.automation.common import Refused
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import LOGGING, ModuleCog
from classes.logging import Setup
from classes.logging.LogRouter import LogRouter
from classes.logging.Setup import DEFAULT, IGNORE_LISTS, LOG_KEYS, MAX_IGNORED  # noqa: F401 (tests)
from classes.support.Transformers import AnyChannelOption, TextChannelOption
from resources.configs.ConfigMapping import ConfigMapping

PAGE = 1900


class ServerLogs(ModuleCog, GroupCog, name="logging", description="Choose where server logs go and what they skip") :
	"""Choose where the server's logs are posted and what is left out of them."""
	module = LOGGING

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="channel", description="Choose where logs are posted, or see where they go now")
	@app_commands.describe(category="Which logs (leave empty to see where every log goes)",
	                       channel="Where to post them (leave empty to stop using a channel for these logs)")
	@app_commands.choices(category=[Choice(name=name, value=name) for name in LOG_KEYS])
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def channel(self, interaction: discord.Interaction, category: Choice[str] | None = None,
	                  channel: TextChannelOption | None = None) :
		"""
		Chooses the channel for a kind of log. Every kind without a channel of its own goes to the `default` channel, so
		one channel is enough. Leave `channel` empty to stop using a separate channel, or leave both empty to see where
		every log goes now.

		Kicks, bans, and changes to channels, roles and the server come from Discord's audit log: give me **View Audit Log** for
		those. If not everyone who can read a log can see the channel that something happened in, the entry only mentions that
		channel, without its name or the details.

		The moderation log is the same setting as `AUTOMOD_LOG` in `/config channels`, and the bot settings log the same
		as `CHANGES_LOG`. Picking a channel for the bot settings log also switches it on, if it was off in `/config toggles`.

		**Permissions:**
		- `Manage Server`
		"""
		guild = interaction.guild
		if category is None :
			await send_response(interaction, self._overview(guild), ephemeral=True)
			return
		key = LOG_KEYS[category.value]
		if channel is None :
			if not Setup.clear_channel(interaction.guild, interaction.user, key) :
				await send_response(interaction, f"The {category.value} log has no channel set. Pick a channel to set one.",
				                    ephemeral=True)
				return
			await send_response(interaction, f"The {category.value} log no longer has a channel." if category.value == DEFAULT
			else f"The {category.value} log now goes to the default log channel, if there is one.", ephemeral=True)
			return
		try :
			Setup.set_channel(interaction.guild, interaction.user, key, channel)
		except Refused as refused :
			await send_response(interaction, f"❌ {refused}", ephemeral=True)
			return
		await send_response(interaction, f"The {category.value} log now goes to {channel.mention}.", ephemeral=True)

	@staticmethod
	def _overview(guild: discord.Guild) -> str :
		lines = ["Where logs go:"]
		for name, key in LOG_KEYS.items() :
			channel_id = LogRouter.channel_id(guild.id, key)
			if channel_id is None :
				where = "not set" if name == DEFAULT else "the default channel"
			else :
				where = f"<#{channel_id}>"
				if guild.get_channel_or_thread(channel_id) is None :
					where = f"⚠️ a channel I can't find (`{channel_id}`), so these logs are not posted"
			lines.append(f"- **{name.capitalize()}**: {where}")
		return "\n".join(lines)

	@app_commands.command(name="ignore", description="Leave channels, roles, members or bots out of the logs")
	@app_commands.describe(channel="A channel or forum, or a category for all its channels",
	                       role="Everyone with this role", user="A member or a bot",
	                       target_id="For remove: an ID from the list, if it no longer shows up")
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["add", "remove", "list"]])
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.guild_only()
	async def ignore(self, interaction: discord.Interaction, action: Choice[str], channel: AnyChannelOption | None = None,
	                 role: discord.Role | None = None, user: discord.User | None = None, target_id: str | None = None) :
		"""
		Leaves things out of the logs: what happens in a channel (or in every channel of a category), and what is done by
		a member, a bot or everyone with a role. Changes to the bot's settings are always logged. Use `add` or `remove`, or
		`list` to see what is ignored. To remove something that was deleted, use its ID from the list.

		**Permissions:**
		- `Manage Server`
		"""
		guild_id = interaction.guild.id
		if action.value == "list" :
			await self._show_ignored(interaction)
			return
		chosen = [(key, target.id) for key, target in (
			(ConfigMapping.LOG_IGNORED_CHANNELS, channel),
			(ConfigMapping.LOG_IGNORED_ROLES, role),
			(ConfigMapping.LOG_IGNORED_BOTS if user is not None and user.bot else ConfigMapping.LOG_IGNORED_USERS, user),
		) if target is not None]
		if action.value == "remove" and target_id is not None and target_id.strip().isdecimal() :
			chosen += [(key, int(target_id)) for key in Setup.lists_with(guild_id, int(target_id))]
		if not chosen :
			await send_response(interaction, f"❌ Pick a channel, role, member or bot to {action.value}.", ephemeral=True)
			return

		lines = Setup.ignore(interaction.guild, interaction.user, chosen, add=action.value == "add")
		await send_response(interaction, "\n".join(lines), ephemeral=True)

	async def _show_ignored(self, interaction: discord.Interaction) -> None :
		pages = ["Left out of the logs:"]
		for key, (title, mention) in IGNORE_LISTS.items() :
			ids = sorted(ConfigData().get_id_list(interaction.guild.id, key))
			for line in [f"**{title}**", *(f"- {mention.format(i)} (`{i}`)" for i in ids)] if ids else () :
				if len(pages[-1]) + len(line) > PAGE :
					pages.append(line)
				else :
					pages[-1] += f"\n{line}"
		if len(pages) == 1 and "\n" not in pages[0] :
			pages = ["Nothing is left out of the logs."]
		await send_response(interaction, pages[0], ephemeral=True)
		for page in pages[1 :] :
			await interaction.followup.send(page, ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(ServerLogs(bot))
