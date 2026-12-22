"""/safety and /panic. The work is done in classes/safety/.

Only the server owner changes the settings: whoever takes over a staff account could otherwise switch the protection
off first.
"""
import functools
import logging

import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog
from discord_py_utilities.permissions import check_missing_channel_permissions
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.Modules import ModuleCog, SAFETY
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import PANIC_MODE, require_scope
from classes.kernel.config.utils import ConfigUtils
from classes.safety import Alerts, Lockdown, Panic, Settings
from classes.safety.Lockdown import CAUSES, ENDING, LockdownError
from classes.support.PermissionNotice import humanize_permission
from classes.support.Transformers import TextChannelOption
from classes.templating import fit
from resources.configs.ConfigMapping import ConfigMapping

NO_PINGS = discord.AllowedMentions.none()
# What the bot needs on the server, and for what.
NEEDED = {
	"manage_roles"    : "lock channels",
	"manage_channels" : "lock channels",
	"manage_guild"    : "pause invites",
}


class Refused(Exception) :
	"""Why a command did nothing. The message is for whoever ran it."""


async def _say(interaction: discord.Interaction, text: str) -> None :
	"""Answers privately, before or after a defer."""
	if interaction.response.is_done() :
		await interaction.followup.send(fit(text), ephemeral=True, allowed_mentions=NO_PINGS)
	else :
		await interaction.response.send_message(fit(text), ephemeral=True, allowed_mentions=NO_PINGS)


def _explained(command) :
	"""For a command's method: tells whoever ran it, privately, why nothing happened."""

	@functools.wraps(command)
	async def run(self, interaction: discord.Interaction, *args, **options) :
		try :
			await command(self, interaction, *args, **options)
		except (Refused, LockdownError) as refused :
			await _say(interaction, f"❌ {refused}")
		except SQLAlchemyError as e :
			logging.error(f"/{interaction.command.qualified_name} in {interaction.guild.id}: {type(e).__name__}")
			await _say(interaction, "❌ I couldn't read or save that right now. Try again in a moment.")

	return run


def _owner_only(interaction: discord.Interaction) -> None :
	if interaction.user.id != interaction.guild.owner_id :
		raise Refused("Only the server owner can change this.")


def _log_change(interaction: discord.Interaction, changes: dict) -> None :
	Queue().add(ConfigUtils.log_change(interaction.guild, changes, user_name=interaction.user.mention))


@app_commands.guild_only()
class SafetyCommands(ModuleCog) :
	"""Protects the server: lock everything at once in an emergency, and get alerts."""
	module = SAFETY

	safety = app_commands.Group(name="safety", description="See how the server is protected", guild_only=True)
	panic = app_commands.Group(name="panic", description="Lock the whole server in an emergency", guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot
		self._resumed = False
		Panic.register(bot.get_guild)

	@Cog.listener("on_ready")
	async def finish_what_a_restart_interrupted(self) :
		"""Once per start. Also for servers that switched the module off: a locked channel must come back."""
		if self._resumed :
			return
		self._resumed = True
		for guild in self.bot.guilds :
			try :
				await Lockdown.resume(guild)
				await Panic.resume(guild)
			except Exception as e :
				logging.error(f"Safety: {guild.id} couldn't be resumed: {type(e).__name__}", exc_info=True)

	# == /safety ==

	@safety.command(name="status", description="See what is switched on, and what I can't protect")
	@require_scope(PANIC_MODE)
	@_explained
	async def status(self, interaction: discord.Interaction) :
		"""
		Shows whether panic mode is on, where alerts go, and which permissions I'm missing to protect the server.

		Permissions:
		- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)
		"""
		guild = interaction.guild
		await _say(interaction, "\n".join([*self._alert_lines(guild), *self._panic_lines(guild), *self._missing(guild)]))

	@staticmethod
	def _alert_lines(guild: discord.Guild) -> list[str] :
		channel = Alerts.channel(guild)
		return [f"**Alerts:** {f'{channel.mention} and' if channel else 'only'} the server owner's DMs"
		        + ("" if channel else ". Pick a channel with `/safety alerts`")]

	@staticmethod
	def _panic_lines(guild: discord.Guild) -> list[str] :
		row, longest = Panic.state(guild.id), Panic.maximum(guild.id)
		if row is None :
			return ["**Panic mode:** off. It lasts "
			        + (f"at most {longest.total_seconds() // 3600:.0f} hours" if longest else "until someone ends it")]
		ends = Panic.ends_at(guild.id)
		text = f"**Panic mode:** 🚨 on since {discord.utils.format_dt(row.started_at, 'f')}, {CAUSES.get(row.cause, '')}"
		if row.state == ENDING :
			text += ". Not everything is back yet: run `/panic off` again"
		return [text + (f". It ends {discord.utils.format_dt(ends, 'R')}" if ends else "")]

	@staticmethod
	def _missing(guild: discord.Guild) -> list[str] :
		held = guild.me.guild_permissions
		lines = [f"- **{humanize_permission(name)}**, to {why}" for name, why in NEEDED.items() if not getattr(held, name)]
		if still_open := Lockdown.still_open(guild) :
			lines.append(f"- {', '.join(f'**{name}**' for name in still_open)}: I can't take a permission from members that I "
			             f"don't have myself, so they keep it in a locked channel")
		return ["**Missing permissions:**", *lines] if lines else []

	@safety.command(name="alerts", description="Choose the channel for alerts")
	@app_commands.describe(channel="Where alerts go; pick one only staff can see. Leave empty for only the owner's DMs")
	@require_scope(PANIC_MODE)
	@_explained
	async def alerts(self, interaction: discord.Interaction, channel: TextChannelOption | None = None) :
		"""
		Alerts about attacks and panic mode go to the server owner by DM, and to this channel. Pick one that only staff can
		see.

		Permissions:
		- Server owner
		"""
		_owner_only(interaction)
		if channel and (missing := check_missing_channel_permissions(channel, ["view_channel", "send_messages"])) :
			raise Refused(f"I need {' and '.join(f'**{humanize_permission(p)}**' for p in missing)} in {channel.mention} "
			              f"to post alerts there.")
		Settings.save(interaction.guild.id, ConfigMapping.SAFETY_ALERT_CHANNEL, channel.id if channel else None)
		_log_change(interaction, {ConfigMapping.SAFETY_ALERT_CHANNEL : f"#{channel.name}" if channel else None})
		await _say(interaction, f"Alerts now go to {channel.mention} and to your DMs." if channel else
		"Alerts now go to your DMs only.")

	# == /panic ==

	@panic.command(name="on", description="Emergency: make every channel read-only and pause invites")
	@require_scope(PANIC_MODE)
	@_explained
	async def panic_on(self, interaction: discord.Interaction) :
		"""
		Starts at once, without asking. Nobody can post, react, start threads or talk in any channel, and nobody can join.
		Administrators can still write, and so can staff roles that a channel explicitly allows to. `/panic off` puts every
		channel back exactly as it was, also after I was restarted.

		Channels made during panic mode aren't locked, unless their category is: run `/panic on` again for those. Changes
		that are made to a locked channel's permissions are lost when panic mode ends.

		Permissions:
		- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		text = await Panic.on(interaction.guild, interaction.user.id)
		await _say(interaction, f"🚨 **Panic mode is on.** {text}\nEnd it with `/panic off`.")

	@panic.command(name="off", description="End panic mode: every channel goes back to how it was")
	@require_scope(PANIC_MODE)
	@_explained
	async def panic_off(self, interaction: discord.Interaction) :
		"""
		Puts the permissions of every channel back exactly as they were before panic mode, and resumes the invites if I paused
		them. If something couldn't be restored, you see what and why; run it again to try the rest.

		Permissions:
		- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		text = await Panic.off(interaction.guild, interaction.user.id)
		if text is None :
			raise Refused("Panic mode isn't on.")
		await _say(interaction, f"🔓 {text}")

	@panic.command(name="maximum", description="Let panic mode end by itself after a number of hours")
	@app_commands.describe(hours="The most hours it can last; 0 for no maximum")
	@require_scope(PANIC_MODE)
	@_explained
	async def panic_maximum(self, interaction: discord.Interaction, hours: app_commands.Range[int, 0, Panic.MAX_HOURS]) :
		"""
		Without a maximum, which is the default, panic mode lasts until someone ends it. A new maximum also counts for panic
		mode that is on now, from when it started.

		Permissions:
		- Server owner
		"""
		_owner_only(interaction)
		Panic.set_maximum(interaction.guild.id, hours)
		_log_change(interaction, {ConfigMapping.PANIC_MAX_HOURS : hours or None})
		await _say(interaction, f"Panic mode now ends by itself after {hours} hour{'' if hours == 1 else 's'}." if hours else
		"Panic mode now lasts until someone ends it.")


async def setup(bot: Bot) :
	await bot.add_cog(SafetyCommands(bot))
