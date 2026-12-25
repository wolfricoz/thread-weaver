"""Per-server module switches.

Every feature belongs to a module. A module is on or off per server, stored as the config key MODULE_<NAME>
(through ConfigData, like every other setting). No key means off, so a new server starts with only the core on.
Core (setup, help, health check, the module switch) is always on and has no key.

- Commands: a cog that belongs to a module inherits ModuleCog and sets `module`. discord.py runs
  ModuleCog.interaction_check before every app command in the cog; while the module is off the command answers
  "this module is off on this server" (ModuleDisabled, handled in modules/logs.py) instead of running.
- Listeners and tasks call `is_enabled(guild_id, NAME)` before acting for a server.
- On the beta bot every module is off for servers that aren't in the beta (AccessControl.outside_beta).
- `set_enabled()` is the one write path: /modules and /setup (classes/setup/Setup.py) use it.
"""
from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands

from classes.kernel.AccessControl import AccessControl, is_beta_bot
from classes.kernel.ConfigData import ConfigData
from database.transactions.ConfigTransactions import ConfigTransactions
from project.data import BOT_NAME

KEY_PREFIX = "MODULE_"


@dataclass(frozen=True)
class Module :
	"""A feature module: what it's called, what it covers, and whether servers can switch it off."""
	name: str
	label: str
	description: str
	covers: tuple[str, ...] = ()
	core: bool = False

	@property
	def key(self) -> str :
		return f"{KEY_PREFIX}{self.name}"


FORUMS = "FORUMS"
MODERATION = "MODERATION"
LOGGING = "LOGGING"
AUTOMATION = "AUTOMATION"
ROLES = "ROLES"
SAFETY = "SAFETY"
UTILITY = "UTILITY"
AUTOMOD = "AUTOMOD"
ENGAGEMENT = "ENGAGEMENT"
BOOSTS = "BOOSTS"
ANALYTICS = "ANALYTICS"
FEEDS = "FEEDS"
TICKETS = "TICKETS"
NETWORKS = "NETWORKS"

# Add a module here, then make its cogs inherit ModuleCog and its listeners check is_enabled().
REGISTRY: dict[str, Module] = {module.name : module for module in (
	Module("CORE", "Core", "Setup, help, the health check and this switch. Always on.",
	       covers=("Config", "General", "ModuleSwitch", "Gdpr", "SavedEmbedCommands",
	               "SetupCommands"), core=True),
	Module(FORUMS, "Forums",
	       "Post tools, reminders, thread pings, keep-alive, clean-up, and forum automod (if Automod is on too).",
	       covers=("Forums", "CleanUp", "ThreadAutoMod", "ForumTask", "ForumThreads", "SolvedPosts", "PostCommands",
	               "KeepAliveCommands", "PostPromotion")),
	Module(AUTOMATION, "Automation", "Autoresponders, and tags: saved answers that members post with /tag.",
	       covers=("AutoresponderCommands",
	               "TagCommands")),
	Module(ROLES, "Roles", "Role panels: members pick their own roles with buttons or a dropdown.",
	       covers=("RolePanelCommands",)),
	Module(SAFETY, "Safety",
	       "Anti-nuke, raid detection, panic mode, staff mode, and channel permissions: copy, set in bulk, templates, undo.",
	       covers=("PermissionCommands",
	               "SafetyCommands",
	               "StaffModeCommands",
	               "RaidMessages",
	               "SnapshotTask")),
	Module(LOGGING, "Logging", "Posts what happens on the server to your log channels.",
	       covers=("ServerLogs", "MessageLogs", "MemberLogs", "VoiceLogs")),
	Module(MODERATION, "Moderation",
	       "Staff groups, cases (warnings, timeouts, kicks and notes) and automatic escalation.",
	       covers=("StaffCommands", "ModerationCommands",
	               "PurgeCommands",
	               "StandingCommands")),
	Module(UTILITY, "Utility",
	       "Sticky messages, channel locks, details about members, roles and the server, and `/afk` for members who are away.",
	       covers=("InfoCommands", "AfkCommands", "AfkListener",
	               "StickyCommands", "StickyListener",
	               "LockCommands", "ScheduleCommands")),
	Module(AUTOMOD, "Automod", "Checks messages against your rules, and forum posts against the settings in `/forum`.",
	       covers=("AutoModCommands", "AutoModListener", "PhishingFeedTask")),
	Module(ENGAGEMENT, "Engagement", "Counting channels, voting on suggestions in a forum, and a starboard.",
	       covers=("CountingCommands",
	               "CountingListener",
	               "SuggestionCommands",
	               "StarboardCommands", "StarboardListener")),
	Module(BOOSTS, "Boosts", "Keeps track of who boosts the server, gives boosters extra roles and a role of their own, and thanks them.",
	       covers=("BoostCommands", "BoostListener", "BoostTask",
	               "BoostRoleCommands")),
	Module(ANALYTICS, "Analytics", "A weekly digest with the server's numbers, for staff.",
	       covers=("DigestCommands",)),
	Module(FEEDS, "Feeds", "Posts new videos, streams, posts and articles from elsewhere in your channels.",
	       covers=("FeedCommands", "FeedTask")),
	Module(TICKETS, "Tickets", "Tickets in threads, and modmail: members message your staff by DM.",
	       covers=("TicketCommands", "TicketListener", "TicketTask", "ModmailCommands", "ModmailDMs")),
	Module(NETWORKS, "Networks", "Premium: links servers with the same owner, to share roles and announcements.",
	       covers=("NetworkCommands", "NetworkRoles", "NetworkTask")),
)}


class ModuleDisabled(app_commands.CheckFailure) :
	"""A command was used while its module is off on this server."""

	def __init__(self, module: Module) :
		self.module = module
		super().__init__(f"The **{module.label}** module is off on this server. "
		                 f"Someone with Manage Server can switch it on with `/modules switch`.")


class NotInBeta(ModuleDisabled) :
	"""A command was used on the beta bot in a server that isn't in the beta."""

	def __init__(self, module: Module) :
		super().__init__(module)
		self.args = (NOT_IN_BETA,)


NOT_IN_BETA = f"This is the beta of {BOT_NAME}, and this server isn't part of it, so every module is off here."


def outside_beta(guild_id: int | None) -> bool :
	"""True only on the beta bot, for a server that isn't in the beta."""
	return guild_id is not None and is_beta_bot() and AccessControl().outside_beta(guild_id)


def get(name: str) -> Module :
	return REGISTRY[name.upper()]


def is_enabled(guild_id: int | None, name: str) -> bool :
	"""True if the module is on for the server. Core is always on; outside a server nothing is gated."""
	module = get(name)
	if module.core or guild_id is None :
		return True
	if outside_beta(guild_id) :
		return False
	return ConfigData().get_toggle(guild_id, module.key, "ENABLED", "DISABLED")


def set_enabled(guild_id: int, name: str, enabled: bool) -> None :
	"""Switches a module on or off for a server. Core can't be switched."""
	module = get(name)
	if module.core :
		raise ValueError(f"{module.label} is core and always on")
	ConfigTransactions().toggle_add(guild_id, module.key, "ENABLED" if enabled else "DISABLED")


def switchable() -> list[Module] :
	return [module for module in REGISTRY.values() if not module.core]


class ModuleCog(commands.Cog) :
	"""Base for a cog that belongs to a module. Set `module` to the module's name."""
	module: str = ""

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		guild_id = interaction.guild.id if interaction.guild else None
		if not is_enabled(guild_id, self.module) :
			raise (NotInBeta if outside_beta(guild_id) else ModuleDisabled)(get(self.module))
		return True
