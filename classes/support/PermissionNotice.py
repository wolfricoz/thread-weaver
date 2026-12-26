"""User-facing permission notices.

When the bot fails an action because it is missing a Discord permission, this module
turns that failure into a clear, actionable message for the people who can actually
fix it (server owner / staff): what is missing, why it matters, and the exact steps to
resolve it. Notices are rate-limited per problem so we never spam a server.

AgeVerifier's classes/permissions_notice.py, kept the same so fixes move between the bots (overhaul item 01-11).
Differences: imports, the bot's name and docs (BOT_NAME, DOCS_URL), PERMISSION_INFO's reasons, the mod channel
(AUTOMOD_LOG instead of approval_channel), and check_guild() for the hourly guild-wide check in ServerTasks.
"""
import logging
import time

import discord
from discord_py_utilities.messages import send_response
from discord_py_utilities.permissions import check_missing_channel_permissions, find_first_accessible_text_channel

from discord_py_utilities.permissions import check_missing_guild_permissions

from classes.kernel.ConfigData import ConfigData
from project.data import BOT_NAME, DOCS_URL
from resources.configs.ConfigMapping import ConfigMapping

# The channel permissions the bot needs to operate in a log channel or forum.
DEFAULT_CHANNEL_PERMS = ["view_channel", "send_messages", "embed_links", "attach_files"]
# In a thread, Discord checks Send Messages in Threads instead of Send Messages.
THREAD_CHANNEL_PERMS = ["view_channel", "send_messages_in_threads", "embed_links", "attach_files"]

# Documentation links surfaced on every notice.
PERMISSIONS_DOCS = DOCS_URL
# Official Discord "Setting Up Permissions" help article.
DISCORD_PERMISSIONS_DOCS = "https://support.discord.com/hc/en-us/articles/206029707-Setting-Up-Permissions-FAQ"

# Friendly label + a short "so it can ..." explanation for each permission we care about.
PERMISSION_INFO = {
	"view_channel"          : ("View Channel", "see the forums and log channels it works in"),
	"send_messages"         : ("Send Messages", "post log messages and reminders"),
	"send_messages_in_threads" : ("Send Messages in Threads", "post reminders and notices in forum posts"),
	"embed_links"           : ("Embed Links", "send log and notice embeds"),
	"attach_files"          : ("Attach Files", "attach thread exports"),
	"read_message_history"  : ("Read Message History", "read forum posts for automod and clean-up"),
	"manage_messages"       : ("Manage Messages", "remove messages that break the server's automod rules"),
	"manage_threads"        : ("Manage Threads", "lock, archive, remove and restore forum posts"),
	"manage_roles"          : ("Manage Roles", "assign and remove roles"),
	"manage_channels"       : ("Manage Channels", "copy forums and their tags"),
	"manage_guild"          : ("Manage Server", "read server settings for the dashboard"),
	"kick_members"          : ("Kick, Approve, and Reject Members", "remove members"),
	"moderate_members"      : ("Timeout Members", "time members out"),
	"create_instant_invite" : ("Create Invite", "generate an invite link for the dashboard"),
}
# The permissions the bot needs server-wide; the hourly check in ServerTasks reports any that are missing.
CORE_GUILD_PERMISSIONS = [
	"view_channel",
	"read_message_history",
	"send_messages",
	"send_messages_in_threads",
	"embed_links",
	"manage_messages",
	"manage_threads",
]
# Discord only offers these on the server role, not in a channel's permission overrides.
SERVER_ONLY_PERMISSIONS = {"kick_members", "moderate_members", "manage_guild", "manage_roles"}


def default_channel_perms(channel) -> list[str] :
	"""The permissions the bot needs in a configured channel, which can also be a thread."""
	return THREAD_CHANNEL_PERMS if isinstance(channel, discord.Thread) else DEFAULT_CHANNEL_PERMS


def humanize_permission(perm: str) -> str:
	"""Return the Discord-facing label for a permission key (e.g. 'send_messages' -> 'Send Messages')."""
	label, _ = PERMISSION_INFO.get(perm, (perm.replace("_", " ").title(), ""))
	return label


def describe_permission(perm: str) -> dict :
	"""The notice wording for one permission as data, for callers that render it themselves (the dashboard)."""
	_, why = PERMISSION_INFO.get(perm, ("", ""))
	return {"permission" : perm, "label" : humanize_permission(perm), "reason" : why}


class PermissionNotice :
	"""Builds and delivers actionable permission notices, with per-problem rate limiting."""

	# guild_id -> {dedupe_key: last_sent_monotonic}
	_last_sent: dict[int, dict[str, float]] = {}
	# Don't nag about the same missing permissions in the same channel more than once an hour.
	_COOLDOWN_SECONDS = 3600

	@classmethod
	def _should_send(cls, guild_id: int, dedupe_key: str) -> bool :
		now = time.monotonic()
		guild_map = cls._last_sent.setdefault(guild_id, {})
		# No 0.0 default: monotonic() counts from host boot, so that would drop every notice in the first hour of uptime.
		last = guild_map.get(dedupe_key)
		if last is not None and now - last < cls._COOLDOWN_SECONDS :
			return False
		guild_map[dedupe_key] = now
		return True

	@staticmethod
	def build_embed(guild: discord.Guild, *, channel=None, missing: list[str] | None = None,
	                purpose: str | None = None) -> discord.Embed :
		"""Compose the notice embed: what is missing, why it matters, and how to fix it."""
		missing = missing or []
		is_channel = isinstance(channel, (discord.abc.GuildChannel, discord.Thread))
		# Always name the server (and channel, when known). This is often DM'd to an owner who
		# runs several servers, so "your server" is useless and a channel mention won't even
		# render outside the guild — spell it out in plain text.
		location = f"**{guild.name}**"
		if is_channel :
			location = f"channel **#{channel.name}** in **{guild.name}**"

		embed = discord.Embed(
			title=f"⚠️ {guild.me.display_name if guild.me else BOT_NAME} is missing permissions",
			colour=discord.Colour.orange(),
		)
		# set_author puts the server name + icon at the very top of the embed as a second signal.
		embed.set_author(name=guild.name, icon_url=guild.icon.url if guild.icon else None)
		reason = f" (needed so I can {purpose})" if purpose else ""
		embed.description = (
			f"I'm missing permissions in {location}{reason}. "
			"Until they're granted, that action will keep failing."
		)

		if missing :
			lines = []
			for perm in missing :
				info = describe_permission(perm)
				lines.append(f"• **{info['label']}**" + (f" — to {info['reason']}" if info['reason'] else ""))
			embed.add_field(name="Missing permissions", value="\n".join(lines)[:1024], inline=False)

		# Tailor the fix steps to whether this is a channel-level or role-level problem.
		# Only these depend on the role order; Manage Server or Manage Channels never do.
		needs_hierarchy = any(p in ("manage_roles", "kick_members", "moderate_members") for p in missing)
		# Name the role staff will actually see in the list; test and white-label bots aren't called BOT_NAME.
		role_name = guild.self_role.name if guild.self_role else BOT_NAME
		channel_perms = [perm for perm in missing if perm not in SERVER_ONLY_PERMISSIONS]
		server_only = [perm for perm in missing if perm in SERVER_ONLY_PERMISSIONS]
		steps = []
		if is_channel and channel_perms :
			steps.append(
				f"Open **{channel.name}** → **Edit Channel → Permissions**, add the **{role_name}** role "
				f"(or the bot itself), and enable {', '.join(f'**{humanize_permission(p)}**' for p in channel_perms)}."
			)
		if is_channel and channel_perms and not server_only :
			steps.append(
				f"Or grant them server-wide: **Server Settings → Roles → {role_name}**, then toggle them **on**."
			)
		else :
			# Some of these can't be set on a channel, so the server role is the only place for them.
			listed = server_only if is_channel and channel_perms else missing
			steps.append(
				f"Go to **Server Settings → Roles → {role_name}** and turn on "
				f"{', '.join(f'**{humanize_permission(p)}**' for p in listed)}."
			)
		if needs_hierarchy :
			steps.append(
				f"Drag the **{role_name}** role **above** the roles it needs to give, remove or kick "
				"(**Server Settings → Roles**) — a bot can only manage members and roles below its own."
			)
		steps.append("When you're done, run the command or action again. This notice stays as it is, so check the result there.")
		embed.add_field(
			name="How to fix",
			value="\n".join(f"{i}. {s}" for i, s in enumerate(steps, start=1))[:1024],
			inline=False,
		)
		embed.add_field(
			name="📖 Guides",
			value=(
				f"• [{BOT_NAME} setup guide]({PERMISSIONS_DOCS})\n"
				f"• [Discord: setting up permissions]({DISCORD_PERMISSIONS_DOCS})"
			),
			inline=False,
		)
		embed.timestamp = discord.utils.utcnow()
		embed.set_footer(text=f"Server: {guild.name} • Sent to you because you manage this server.")
		return embed

	@staticmethod
	def _mod_channel_id(guild_id: int) -> int :
		"""The configured automod log channel's id, or 0. This bot's equivalent of AgeVerifier's approval channel."""
		try :
			value = ConfigData().get_key(guild_id, ConfigMapping.AUTOMOD_LOG, 0)
			return int(value) if str(value).isdigit() else 0
		except Exception :
			return 0

	@classmethod
	async def check_guild(cls, guild: discord.Guild, *, user=None, throttle: bool = True) -> list[str] :
		"""Checks the bot's server-wide permissions and sends a notice if any are missing. Not in AgeVerifier:
		this bot's hourly server task calls it. Returns the missing permissions (empty if all are there)."""
		missing = check_missing_guild_permissions(guild, CORE_GUILD_PERMISSIONS) or []
		if missing :
			await cls.notify(guild, missing=missing, user=user, throttle=throttle)
		return missing

	@staticmethod
	def _can_embed(target) -> bool :
		"""Whether ``target`` can render an embed. DMs always can; a guild channel can only if the
		bot has embed_links there."""
		if isinstance(target, (discord.abc.GuildChannel, discord.Thread)) :
			return not check_missing_channel_permissions(target, ["embed_links"])
		return True

	@staticmethod
	def _links_view() -> discord.ui.View :
		"""A view with link buttons to the docs. Link buttons render even when the target is
		missing embed_links, so the guides stay reachable in the worst case."""
		view = discord.ui.View()
		view.add_item(discord.ui.Button(label=f"{BOT_NAME}: Setup Guide", style=discord.ButtonStyle.link,
		                                url=PERMISSIONS_DOCS))
		view.add_item(discord.ui.Button(label="Discord: Permissions Help", style=discord.ButtonStyle.link,
		                                url=DISCORD_PERMISSIONS_DOCS))
		return view

	@classmethod
	async def respond(cls, interaction: discord.Interaction, *, missing: list[str], channel=None,
	                  purpose: str | None = None) -> None :
		"""Answer a command with the notice itself, privately, for when the person who ran it can fix it.
		Ephemeral responses render embeds whatever the channel's permissions are. Never raises."""
		try :
			embed = cls.build_embed(interaction.guild, channel=channel, missing=missing, purpose=purpose)
			if interaction.response.is_done() :
				# Deferred (as /config setup is): send_response would post this in the channel for everyone.
				await interaction.followup.send(embed=embed, view=cls._links_view(), ephemeral=True)
				return
			await send_response(interaction, " ", embed=embed, view=cls._links_view(), ephemeral=True)
		except Exception as e :
			logging.error(f"Failed to respond with a permission notice in {getattr(interaction.guild, 'id', '?')}: {e}", exc_info=True)

	@classmethod
	async def notify(cls, guild: discord.Guild, *, channel=None, missing: list[str] | None = None,
	                 purpose: str | None = None, user=None, throttle: bool = True) -> bool :
		"""Deliver a permission notice for ``guild``.

		If ``missing`` is not supplied and a channel is given, the missing channel permissions are
		computed automatically.

		Delivery prefers a place staff can see and act on fast: the configured approval/mod
		channel, then any accessible text channel, then a DM to ``user`` (whoever triggered the
		action), then a DM to the guild owner.

		``throttle`` controls the anti-spam cooldown: pass ``True`` (default) for
		loops/events/background sends so the same problem is reported at most once an hour, and
		``False`` for command-driven checks so the user gets a fresh answer every time they ask.

		Returns True if a notice was sent. Never raises — it is safe to call from an exception
		handler.
		"""
		try :
			if guild is None :
				return False

			if missing is None and isinstance(channel, (discord.abc.GuildChannel, discord.Thread)) :
				missing = check_missing_channel_permissions(channel, default_channel_perms(channel))
			missing = [m for m in (missing or []) if m]
			if not missing :
				return False

			# Commands (throttle=False) always report; loops/events are rate-limited per problem.
			if throttle :
				channel_id = getattr(channel, "id", "guild")
				dedupe_key = f"{channel_id}:{','.join(sorted(missing))}:{purpose or ''}"
				if not cls._should_send(guild.id, dedupe_key) :
					logging.debug(f"Permission notice for {guild.id} ({dedupe_key}) suppressed by cooldown.")
					return False

			embed = cls.build_embed(guild, channel=channel, missing=missing, purpose=purpose)
			# Plain-text fallback used only for targets that can't render embeds (a channel missing
			# `embed_links` — often the very permission that's missing). Like the embed, it always
			# names the server (and channel) since it may land in a DM to an owner who runs several
			# servers.
			if isinstance(channel, (discord.abc.GuildChannel, discord.Thread)) :
				location_text = f"#{channel.name} in {guild.name}"
			else :
				location_text = guild.name
			perms_text = ', '.join(humanize_permission(p) for p in missing)
			fallback = (
				f"⚠️ **{BOT_NAME} is missing permissions in {location_text}**\n"
				f"Missing: {perms_text}"
				+ (f" — needed so I can {purpose}" if purpose else "") + "\n"
				f"How to fix: enable these for the **{guild.self_role.name if guild.self_role else BOT_NAME}** role (**Server Settings → Roles**, "
				f"or the channel's permissions), then trigger the action again.\n"
				f"Guide: <{PERMISSIONS_DOCS}>"
			)

			# Delivery cascade, in order of how quickly staff can act on it: mod channel -> any
			# accessible channel -> the triggering user's DMs -> the owner's DMs. Never target the
			# broken channel itself.
			targets = []
			mod_channel = guild.get_channel_or_thread(cls._mod_channel_id(guild.id))
			if mod_channel is not None and mod_channel != channel :
				targets.append(mod_channel)
			accessible = find_first_accessible_text_channel(guild)
			if accessible is not None and accessible != channel and accessible not in targets :
				targets.append(accessible)
			if user is not None and user not in targets :
				targets.append(user)
			if guild.owner is not None and guild.owner not in targets :
				targets.append(guild.owner)

			for target in targets :
				try :
					# Use the embed where it will render; fall back to plain text only where the
					# target can't show embeds (channel missing embed_links). Fresh view per send:
					# link buttons carry no state, but avoid reusing one View across messages.
					if cls._can_embed(target) :
						await target.send(embed=embed, view=cls._links_view())
					else :
						await target.send(content=fallback, view=cls._links_view())
					logging.info(f"Sent permission notice to {getattr(target, 'name', target)} in {guild.name} ({guild.id}).")
					return True
				except (discord.Forbidden, discord.HTTPException) as e :
					logging.debug(f"Permission notice delivery to {target} failed: {e}")
					continue

			logging.warning(f"Could not deliver permission notice for {guild.name} ({guild.id}); no reachable target.")
			return False
		except Exception as e :
			logging.error(f"Failed to build/send permission notice for guild {getattr(guild, 'id', '?')}: {e}", exc_info=True)
			return False
