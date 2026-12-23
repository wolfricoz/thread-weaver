"""/safety, /panic and /antinuke. The work is done in classes/safety/.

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
from classes.kernel.StaffScopes import PANIC_MODE, RESTORE_ROLES, require_scope
from classes.kernel.config.utils import ConfigUtils
from classes.permissions.Roles import safe_name
from classes.safety import Alerts, AntiNuke, Lockdown, Panic, Settings
from classes.safety.AntiNuke import AntiNukeError
from classes.safety.Lockdown import CAUSES, ENDING, LockdownError
from classes.support.PermissionNotice import humanize_permission
from classes.support.Transformers import TextChannelOption
from classes.templating import fit
from resources.configs.ConfigMapping import ConfigMapping

NO_PINGS = discord.AllowedMentions.none()
# What the bot needs on the server, and for what.
NEEDED = {
	"view_audit_log"  : "see who does what, for anti-nuke",
	"manage_roles"    : "lock channels and take roles from an attacker",
	"manage_channels" : "lock channels",
	"manage_guild"    : "pause invites",
	"kick_members"    : "kick an attacker, if you choose that response",
}
ON_OFF = [app_commands.Choice(name="On", value="on"), app_commands.Choice(name="Off", value="off")]
THREATS = [app_commands.Choice(name=label, value=threat) for threat, (_, label, _) in AntiNuke.WATCHED.items()]
RESPONSES = [app_commands.Choice(name=label.capitalize(), value=response) for response, label in
             AntiNuke.RESPONSES.items()]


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
		except (Refused, LockdownError, AntiNukeError) as refused :
			await _say(interaction, f"❌ {refused}")
		except SQLAlchemyError as e :
			logging.error(f"/{interaction.command.qualified_name} in {interaction.guild.id}: {type(e).__name__}")
			await _say(interaction, "❌ I couldn't read or save that right now. Try again in a moment.")

	return run


def _first(roles_or_members: list, shown: int = 10) -> str :
	"""The first names of a list."""
	more = len(roles_or_members) - shown
	names = ", ".join(f"**{safe_name(one.name)}**" for one in roles_or_members[:shown])
	return names + (f" and {more} more" if more > 0 else "")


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
	antinuke = app_commands.Group(name="antinuke", description="Stop a staff account or bot that takes the server apart",
	                              guild_only=True)
	panic = app_commands.Group(name="panic", description="Lock the whole server in an emergency", guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot
		self._started = False
		self._resumed: set[int] = set()
		Panic.register(bot.get_guild)

	@Cog.listener("on_ready")
	async def finish_what_a_restart_interrupted(self) :
		"""Once per server per start. Also for servers that switched the module off: a locked channel must come back."""
		self._started = True
		for guild in list(self.bot.guilds) :
			await self._resume(guild)

	@Cog.listener("on_guild_available")
	async def finish_it_after_an_outage(self, guild: discord.Guild) :
		"""For a server that wasn't available at the start. Discord sends this at the start too: on_ready does those."""
		if self._started :
			await self._resume(guild)

	async def _resume(self, guild: discord.Guild) -> None :
		if guild.id in self._resumed or guild.unavailable :
			return
		self._resumed.add(guild.id)
		try :
			await Lockdown.resume(guild)
			await Panic.resume(guild)
		except Exception as e :
			self._resumed.discard(guild.id)  # so it's tried again when the server comes back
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
		antinuke = "on" if AntiNuke.is_on(guild.id) else "off"
		await _say(interaction, "\n".join([
			*self._alert_lines(guild), f"**Anti-nuke:** {antinuke}. More with `/antinuke status`", *self._panic_lines(guild),
			*self._missing(guild)]))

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


	# == /antinuke ==

	@antinuke.command(name="switch", description="Switch anti-nuke on or off")
	@app_commands.describe(state="On or off")
	@app_commands.choices(state=ON_OFF)
	@require_scope(PANIC_MODE)
	@_explained
	async def antinuke_switch(self, interaction: discord.Interaction, state: app_commands.Choice[str]) :
		"""
		Anti-nuke watches Discord's audit log for a staff account or bot that takes the server apart: deleting channels or
		roles, kicking, banning or pruning members, making webhooks, handing out staff permissions, or adding bots. Past a
		limit it takes all their roles and alerts you. It's off until you switch it on. It never bans.

		It ignores you, me, and everyone on the trusted list. Put bots that kick or ban, such as Banwatch, on that list first.
		I can only take roles that are below my own, so drag my role above your staff roles.

		Permissions:
		- Server owner
		- The bot needs View Audit Log and Manage Roles, and Kick Members if it should kick
		"""
		_owner_only(interaction)
		on = state.value == "on"
		Settings.save(interaction.guild.id, ConfigMapping.ANTINUKE_ENABLED, "ENABLED" if on else "DISABLED")
		_log_change(interaction, {ConfigMapping.ANTINUKE_ENABLED : "ENABLED" if on else "DISABLED"})
		if not on :
			await _say(interaction, "Anti-nuke is off.")
			return
		await _say(interaction, "\n".join(["Anti-nuke is on. See the limits with `/antinuke status`.",
		                                   *self._weak_spots(interaction.guild)]))

	@antinuke.command(name="status", description="See the limits, the trusted list, and who I can't stop")
	@require_scope(PANIC_MODE)
	@_explained
	async def antinuke_status(self, interaction: discord.Interaction) :
		"""
		Shows what anti-nuke watches, at which number it steps in and what it then does, who is trusted, and which staff roles
		and bots it can't stop.

		Permissions:
		- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)
		"""
		guild = interaction.guild
		lines = [f"**Anti-nuke:** {'on' if AntiNuke.is_on(guild.id) else 'off'}. Counted per person, over "
		         f"{AntiNuke.WINDOW // 60} minutes:"]
		for threat, (_, label, _) in AntiNuke.WATCHED.items() :
			limit = AntiNuke.limit_of(guild.id, threat)
			what = f"at {limit}: {AntiNuke.RESPONSES[AntiNuke.response_to(guild.id, threat)]}" if limit else "not watched"
			lines.append(f"- {label}: {what}")
		trusted = AntiNuke.trusted(guild.id)
		lines.append(f"**Trusted:** you, me{''.join(f', <@{user_id}>' for user_id in trusted)}" if
		             interaction.user.id == guild.owner_id else
		             f"**Trusted:** the server owner, me{''.join(f', <@{user_id}>' for user_id in trusted)}")
		await _say(interaction, "\n".join([*lines, *self._weak_spots(guild)]))

	@staticmethod
	def _weak_spots(guild: discord.Guild) -> list[str] :
		"""What anti-nuke can't do on this server now."""
		lines = []
		if not guild.me.guild_permissions.view_audit_log :
			lines.append("⚠️ I need **View Audit Log**. Without it I see nothing, and anti-nuke does nothing.")
		if not guild.me.guild_permissions.manage_roles :
			lines.append("⚠️ I need **Manage Roles**. Without it I can only alert you.")
		if roles := AntiNuke.out_of_reach(guild) :
			lines.append(f"⚠️ I can't take these staff roles, because my own role isn't above them: {_first(roles)}. Drag my role "
			             f"higher in **Server Settings → Roles**.")
		if bots := AntiNuke.untrusted_bots(guild) :
			lines.append(f"⚠️ These bots have staff permissions and aren't trusted: {_first(bots)}. Trust the ones that kick, "
			             f"ban or change many things with `/antinuke trust`. I can't take a bot's own role away; I can only "
			             f"kick it.")
		return lines

	@antinuke.command(name="trust", description="Let anti-nuke ignore a member or bot")
	@app_commands.describe(user="The member or bot")
	@require_scope(PANIC_MODE)
	@_explained
	async def antinuke_trust(self, interaction: discord.Interaction, user: discord.User) :
		"""
		Anti-nuke ignores everything a trusted member or bot does, so keep this list short: if their account is stolen, it
		won't step in.

		Permissions:
		- Server owner
		"""
		await _say(interaction, AntiNuke.trust(interaction.user, user))

	@antinuke.command(name="untrust", description="Take a member or bot off the trusted list")
	@app_commands.describe(user="The member or bot")
	@require_scope(PANIC_MODE)
	@_explained
	async def antinuke_untrust(self, interaction: discord.Interaction, user: discord.User) :
		"""
		Anti-nuke counts what they do again.

		Permissions:
		- Server owner
		"""
		await _say(interaction, AntiNuke.untrust(interaction.user, user.id))

	@antinuke.command(name="limit", description="Change how many times is too many")
	@app_commands.describe(threat="What to watch", number="Step in at this number within 10 minutes; 0 to not watch it")
	@app_commands.choices(threat=THREATS)
	@require_scope(PANIC_MODE)
	@_explained
	async def antinuke_limit(self, interaction: discord.Interaction, threat: app_commands.Choice[str],
	                         number: app_commands.Range[int, 0, AntiNuke.MAX_LIMIT]) :
		"""
		The defaults are 3 deleted channels, 3 deleted roles, 5 kicks, 5 bans and 5 new webhooks, and 1 for pruning, handing
		out staff permissions and adding a bot.

		Permissions:
		- Server owner
		"""
		_owner_only(interaction)
		key = AntiNuke.LIMIT_KEYS[AntiNuke.Threat(threat.value)]
		Settings.save(interaction.guild.id, key, number)
		_log_change(interaction, {key : number})
		await _say(interaction, f"{threat.name}: " + (f"anti-nuke now steps in at {number}." if number else
		                                              "anti-nuke no longer watches this."))

	@antinuke.command(name="response", description="Change what happens at a limit")
	@app_commands.describe(threat="For which limit", response="What to do")
	@app_commands.choices(threat=THREATS, response=RESPONSES)
	@require_scope(PANIC_MODE)
	@_explained
	async def antinuke_response(self, interaction: discord.Interaction, threat: app_commands.Choice[str],
	                            response: app_commands.Choice[str]) :
		"""
		By default anti-nuke takes all their roles. You and the alert channel hear about it in every case, with a button to
		give the roles back.

		Permissions:
		- Server owner
		"""
		_owner_only(interaction)
		key = AntiNuke.RESPONSE_KEYS[AntiNuke.Threat(threat.value)]
		Settings.save(interaction.guild.id, key, response.value.upper())
		_log_change(interaction, {key : response.value.upper()})
		await _say(interaction, f"{threat.name}, past the limit: {AntiNuke.RESPONSES[AntiNuke.Response(response.value)]}.")

	@antinuke.command(name="restore", description="Give someone the roles back that anti-nuke took")
	@app_commands.describe(user="Whose roles")
	@require_scope(RESTORE_ROLES)
	@_explained
	async def antinuke_restore(self, interaction: discord.Interaction, user: discord.User) :
		"""
		The same as the button under the alert. Nobody can do this for themselves, and the roles must be below your own
		highest role, unless you're the server owner.

		Permissions:
		- Server owner, or a staff group that may give roles back (Administrator while there are no staff groups)
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await _say(interaction, await AntiNuke.restore(interaction.guild, user.id, interaction.user))


async def setup(bot: Bot) :
	await bot.add_cog(SafetyCommands(bot))
