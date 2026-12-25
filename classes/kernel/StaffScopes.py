"""Staff scopes: which roles may use which of the bot's staff permissions, and where (section 03, runbook item 03-1).

A scope is one staff permission, such as "forum.staff" or "cases.warn". The server owner gives roles a staff group
(Moderator, Senior moderator or Admin) with /staff group. A group starts with the scopes whose `presets` name it; the
owner can allow or deny scopes and limit the group to channels.

Adding a scope is one line in SCOPES. Then:

    @app_commands.command(...)
    @require_scope("cases.warn")                                     # app commands: checks the channel it's used in
    if has_scope(member, "cases.warn", channel) :                    # buttons, listeners and tasks

A command that acts on another channel than the one it's used in also asks has_scope() about that channel.

Who has a scope:
- No staff groups on the server: members with one of the scope's Discord permissions, or Administrator.
- Any staff group: the owner, and members whose group has the scope in that channel. Discord permissions, including
  Administrator, no longer count. This stays so while the Moderation module is off, or anyone with Manage Server could
  lift the owner's limits by switching it off.
- Exception: a scope with `administrators=True` stays with Administrators next to the groups. Only for what an
  Administrator can do by hand on Discord anyway, such as changing channel permissions.
- In doubt nobody: an unknown channel, a deleted role or channel, or a failing database never gives access. A scope
  added in an update isn't given to existing groups; the owner allows it.

Only the owner can change groups. set_role() and the functions after it are the one write path, for /staff and the
dashboard: each takes the member who asks (`by`), refuses anyone but the owner, and logs the change.
"""
import logging
import re
from dataclasses import dataclass

import discord
from discord import app_commands
from sqlalchemy.exc import SQLAlchemyError

from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import LogEntry
from classes.staffmode.Settings import role_id as staff_mode_role
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions
from database.transactions.StaffScopeTransactions import StaffScopeTransactions

MODERATOR, SENIOR, ADMIN = "moderator", "senior", "admin"
GROUPS = {MODERATOR : "Moderator", SENIOR : "Senior moderator", ADMIN : "Admin"}

# Which groups get a scope by default.
MODERATORS_UP = (MODERATOR, SENIOR, ADMIN)
SENIORS_UP = (SENIOR, ADMIN)
ADMINS = (ADMIN,)
NOBODY = ()  # the owner has to allow it

# Per group; keeps the list and the log readable.
MAX_ROLES = 25
MAX_CHANNELS = 25


@dataclass(frozen=True)
class Scope :
	"""One staff permission: who gets it by default, and which Discord permissions stand in for it."""
	name: str
	label: str  # completes "can ...", for /staff
	presets: tuple[str, ...]
	# Without staff groups, any one of these gives the scope. Administrator always does.
	permissions: tuple[str, ...]
	# Without groups: False also needs the permission in the channel itself, True ignores channel overrides.
	serverwide: bool = False
	# With groups: True lets Administrators keep the scope, in every channel. See the module's docstring.
	administrators: bool = False

	def __post_init__(self) :
		if not re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", self.name) :
			raise ValueError(f"Scope names look like area.action: {self.name}")
		unknown = (set(self.presets) - set(GROUPS)) | (set(self.permissions) - set(discord.Permissions.VALID_FLAGS))
		if unknown :
			raise ValueError(f"{self.name}: unknown {sorted(unknown)}")


FORUM_STAFF = "forum.staff"
MANAGE_EMBEDS = "embeds.manage"
MANAGE_AUTORESPONDERS = "autoresponders.manage"
MANAGE_TAGS = "tags.manage"
ROLE_PANELS = "roles.panels"
CHANGE_PERMISSIONS = "permissions.change"
PANIC_MODE = "safety.panic"
RESTORE_ROLES = "safety.restore"
RESTORE_CHANNELS = "safety.channels"
MANAGE_AUTOMOD = "automod.manage"
AUTOMOD_EXEMPT = "automod.exempt"
MANAGE_ENGAGEMENT = "engagement.manage"
DECIDE_SUGGESTIONS = "suggestions.decide"
PURGE_MESSAGES = "messages.purge"
MANAGE_BOOSTS = "boosts.manage"
MANAGE_ANALYTICS = "analytics.manage"
MANAGE_STICKY = "channels.sticky"
LOCK_CHANNELS = "channels.lock"
MANAGE_FEEDS = "feeds.manage"
MANAGE_TICKETS = "tickets.manage"
HANDLE_TICKETS = "tickets.handle"
UNCLAIM_TICKETS = "tickets.unclaim"
ANNOUNCE = "networks.announce"

# Add a scope here: name, label, default groups, Discord permissions without groups.
SCOPES: dict[str, Scope] = {scope.name : scope for scope in (
	Scope(FORUM_STAFF, "act as staff in forums", MODERATORS_UP,
	      ("manage_messages", "manage_guild", "manage_channels"), serverwide=True),
	Scope(MANAGE_EMBEDS, "make and post embeds", SENIORS_UP, ("manage_guild",)),
	Scope(MANAGE_AUTORESPONDERS, "manage autoresponders", SENIORS_UP, ("manage_guild",)),
	Scope(MANAGE_TAGS, "make and change tags", MODERATORS_UP, ("manage_messages", "manage_guild")),
	Scope(ROLE_PANELS, "build role panels", ADMINS, ("manage_roles",), serverwide=True),
	Scope(MANAGE_BOOSTS, "set up booster perks", ADMINS, ("manage_roles",), serverwide=True),
	Scope(MANAGE_TICKETS, "set up tickets and modmail", ADMINS, ("manage_guild",)),
	# Next to the staff role of the ticket's type.
	Scope(HANDLE_TICKETS, "handle tickets", MODERATORS_UP, ("manage_messages", "manage_threads")),
	Scope(UNCLAIM_TICKETS, "release tickets that someone else claimed", SENIORS_UP, ("manage_guild",)),
	Scope(CHANGE_PERMISSIONS, "change channel permissions", NOBODY, ("administrator",), administrators=True),
	# Cases are about a member, not a channel, so channel overrides don't matter without groups.
	Scope("cases.warn", "warn members", MODERATORS_UP, ("manage_messages", "moderate_members"), serverwide=True),
	Scope("cases.timeout", "time members out", MODERATORS_UP, ("moderate_members",), serverwide=True),
	Scope("cases.kick", "kick members", SENIORS_UP, ("kick_members",), serverwide=True),
	Scope("cases.note", "write notes about members", MODERATORS_UP, ("manage_messages", "moderate_members"),
	      serverwide=True),
	Scope("cases.view", "see cases and members' history", MODERATORS_UP, ("manage_messages", "moderate_members"),
	      serverwide=True),
	Scope("cases.edit", "edit cases", MODERATORS_UP, ("manage_messages", "moderate_members"), serverwide=True),
	Scope("cases.delete", "delete cases", SENIORS_UP, ("manage_guild",), serverwide=True),
	Scope(PANIC_MODE, "lock the whole server with panic mode", ADMINS, ("administrator",), serverwide=True),
	Scope(RESTORE_ROLES, "give back roles that anti-nuke took", ADMINS, ("administrator",), serverwide=True),
	# It shows the names of private channels too, so only for who can manage them all.
	Scope(RESTORE_CHANNELS, "see and restore deleted channels, private ones too", NOBODY, ("administrator",),
	      serverwide=True, administrators=True),
	Scope("cases.settings", "change the settings for cases and escalation", ADMINS, ("manage_guild",), serverwide=True),
	Scope(MANAGE_AUTOMOD, "manage automod rules", ADMINS, ("manage_guild",), serverwide=True),
	Scope(AUTOMOD_EXEMPT, "post without automod rules", MODERATORS_UP,
	      ("manage_messages", "manage_guild", "manage_channels"), serverwide=True),
	Scope(MANAGE_ENGAGEMENT, "set up counting, suggestions and the starboard", SENIORS_UP, ("manage_guild",)),
	Scope(DECIDE_SUGGESTIONS, "decide on suggestions", MODERATORS_UP, ("manage_messages", "manage_guild")),
	Scope(MANAGE_FEEDS, "set up feeds", SENIORS_UP, ("manage_guild",)),
	Scope(PURGE_MESSAGES, "delete many messages at once", MODERATORS_UP, ("manage_messages",)),
	Scope(MANAGE_ANALYTICS, "set up the weekly digest", ADMINS, ("manage_guild",), serverwide=True),
	Scope(MANAGE_STICKY, "set up sticky messages", MODERATORS_UP, ("manage_messages",)),
	Scope(LOCK_CHANNELS, "lock and unlock channels", MODERATORS_UP, ("manage_channels",)),
	# From the home server it posts in other servers too, where this person may not be staff.
	Scope(ANNOUNCE, "post announcements in every server of the network", NOBODY, ("administrator",), serverwide=True),
)}


@dataclass(frozen=True)
class Group :
	"""A role with its staff group, as stored."""
	role_id: int
	name: str
	scopes: frozenset[str]
	channels: frozenset[int] | None  # None: everywhere

	def allows(self, scope: str, places: set[int]) -> bool :
		return scope in self.scopes and (self.channels is None or bool(self.channels & places))


class StaffGroupError(Exception) :
	"""A change to the staff groups that was refused. The message is for whoever asked."""


# == Checking ==

_cache: dict[int, tuple[Group, ...]] = {}


def clear_cache() -> None :
	_cache.clear()


def get(scope: str) -> Scope :
	"""The scope. An unknown name raises KeyError, so a typo is never a scope that someone has."""
	return SCOPES[scope]


def groups(guild_id: int) -> tuple[Group, ...] :
	"""The server's roles with a staff group. Read on every message, so kept in memory until a change."""
	if guild_id not in _cache :
		_cache[guild_id] = tuple(
			Group(row.role_id, row.group_name, frozenset(filter(None, row.commands.split(","))),
			      None if row.channels is None else frozenset(int(c) for c in row.channels.split(",") if c.isdigit()))
			for row in StaffScopeTransactions().for_server(guild_id))
	return _cache[guild_id]


def _places(channel) -> set[int] :
	"""The ids a group's channel limit can name for this channel: itself, a thread's channel, and the category."""
	parent = channel.parent if isinstance(channel, discord.Thread) else channel
	return {getattr(channel, "id", None), getattr(channel, "parent_id", None),
	        getattr(parent, "category_id", None)} - {None}


def _discord_allows(member: discord.Member, scope: Scope, channel) -> bool :
	"""The rule without staff groups. A user who isn't a member (a webhook, someone who left) has no permissions to
	read, so asking about one raises AttributeError."""
	wanted = ("administrator", *scope.permissions)
	held = [name for name in wanted if getattr(member.guild_permissions, name)]
	if not held or channel is None or scope.serverwide :
		return bool(held)
	try :
		here = channel.permissions_for(member)
	except discord.ClientException :  # a thread whose channel the bot can't see
		return False
	return any(getattr(here, name) for name in held)


def has_scope(member: discord.Member, scope: str, channel=None) -> bool :
	"""Whether the member may do this in this channel. Without a channel, a group limited to channels doesn't count."""
	definition = get(scope)
	guild = getattr(member, "guild", None)
	try :
		mapped = groups(guild.id) if guild is not None else ()
	except SQLAlchemyError as e :
		logging.error(f"Refused {scope} in {guild.id}: the staff groups can't be read: {e}")
		return False
	if not mapped :
		return _discord_allows(member, definition, channel)
	if member.id == guild.owner_id or definition.administrators and member.guild_permissions.administrator :
		return True
	roles = {role.id for role in member.roles}
	places = _places(channel)
	return any(group.role_id in roles and group.allows(scope, places) for group in mapped)


def has_scope_somewhere(member: discord.Member, scope: str) -> bool :
	"""Whether the member may do this in at least one channel: they could use the command there. For the dashboard,
	which has no channel to be in. Ask has_scope() about the channel a change is for."""
	return has_scope(member, scope) or any(has_scope(member, scope, channel) for channel in member.guild.channels)


def require_scope(scope: str) :
	"""The check for an app command: the member needs the scope in the channel the command is used in."""
	get(scope)  # a typo fails when the cog loads

	def allowed(interaction: discord.Interaction) -> bool :
		return interaction.guild is not None and has_scope(interaction.user, scope, interaction.channel)

	return app_commands.check(allowed)


# == Changing: only the owner ==

def set_role(by: discord.Member, group: str, role: discord.Role) -> str :
	"""Gives a role a staff group, with that group's current scopes and channels, or its preset if it's new."""
	_owner_only(by)
	if role.is_default() or role.managed :
		raise StaffGroupError("Pick a role you hand out yourself, not @everyone or one managed by Discord or a bot.")
	if BoosterRoleTransactions().is_booster_role(role.id) :
		raise StaffGroupError("That role belongs to a member who boosts the server: they choose its name.")
	if role.id == staff_mode_role(by.guild.id) :
		raise StaffGroupError("That's the Staff mode role. Members only have it for a short time, so it can't be a staff group.")
	mapped = groups(by.guild.id)
	same = [g for g in mapped if g.name == group]
	if any(g.role_id == role.id for g in same) :
		raise StaffGroupError(f"{role.mention} already has the **{GROUPS[group]}** group.")
	if len(same) >= MAX_ROLES :
		raise StaffGroupError(f"A group can have {MAX_ROLES} roles.")
	scopes, channels = (same[0].scopes, same[0].channels) if same else (_preset(group), None)
	text = _change(by, f"gave {role.mention} the **{GROUPS[group]}** staff group", StaffScopeTransactions().set_role,
	               role.id, group, commands=_join(scopes), channels=_join(channels))
	if not mapped :
		text += ("\nThis is the first staff group, so from now on only you and roles with a group are staff for me. "
		         "Administrator, Manage Server or Manage Messages alone no longer count. "
		         "Only `/permissions` stays open to Administrators.")
	return text


def remove_role(by: discord.Member, role_id: int) -> str :
	_owner_only(by)
	mapped = groups(by.guild.id)
	if all(g.role_id != role_id for g in mapped) :
		raise StaffGroupError("That role has no staff group.")
	text = _change(by, f"took the staff group from <@&{role_id}> (`{role_id}`)", StaffScopeTransactions().remove_role,
	               role_id)
	if len(mapped) == 1 :
		text += "\nThat was the last staff group, so Discord permissions such as Manage Messages decide again."
	return text


def allow(by: discord.Member, group: str, scope: str) -> str :
	current = _current(by, group)
	definition = _known(scope)
	if scope in current.scopes :
		raise StaffGroupError(f"The **{GROUPS[group]}** group can already {definition.label}.")
	return _update(by, group, f"allowed the **{GROUPS[group]}** group to {definition.label} (`{scope}`)",
	               commands=_join(current.scopes | {scope}))


def deny(by: discord.Member, group: str, scope: str) -> str :
	current = _current(by, group)
	definition = _known(scope)
	if scope not in current.scopes :
		raise StaffGroupError(f"The **{GROUPS[group]}** group already can't {definition.label}.")
	return _update(by, group, f"stopped letting the **{GROUPS[group]}** group {definition.label} (`{scope}`)",
	               commands=_join(current.scopes - {scope}))


def reset(by: discord.Member, group: str) -> str :
	"""Back to the preset's scopes. The channels stay."""
	_current(by, group)
	return _update(by, group, f"reset the **{GROUPS[group]}** group to its default permissions",
	               commands=_join(_preset(group)))


def limit(by: discord.Member, group: str, channel: discord.abc.GuildChannel) -> str :
	"""Limits the group to this channel or category, next to the ones it's already limited to."""
	channels = _current(by, group).channels or frozenset()
	if channel.id in channels :
		raise StaffGroupError(f"The **{GROUPS[group]}** group already works in {channel.mention}.")
	if len(channels) >= MAX_CHANNELS :
		raise StaffGroupError(f"A group can be limited to {MAX_CHANNELS} channels. Pick a category instead.")
	return _update(by, group, f"let the **{GROUPS[group]}** group work in {channel.mention}, and only in the channels "
	                          f"on its list", channels=_join(channels | {channel.id}))


def unlimit(by: discord.Member, group: str, channel: discord.abc.GuildChannel | None = None) -> str :
	"""Takes one channel off the group's list, or without a channel lets the group work everywhere."""
	channels = _current(by, group).channels
	if channels is None :
		raise StaffGroupError(f"The **{GROUPS[group]}** group already works in every channel.")
	if channel is None :
		return _update(by, group, f"let the **{GROUPS[group]}** group work in every channel", channels=None)
	if channel.id not in channels :
		raise StaffGroupError(f"{channel.mention} isn't on the **{GROUPS[group]}** group's list.")
	if len(channels) == 1 :  # an empty list must not quietly turn into "everywhere"
		raise StaffGroupError("That's the group's only channel. Leave `channel` empty to let it work in every channel, "
		                      "or remove the group's roles.")
	return _update(by, group, f"took {channel.mention} off the **{GROUPS[group]}** group's channels",
	               channels=_join(channels - {channel.id}))


def _owner_only(by: discord.Member) -> None :
	if by.id != by.guild.owner_id :
		raise StaffGroupError("Only the server owner can change staff groups.")


def _known(scope: str) -> Scope :
	if scope not in SCOPES :
		raise StaffGroupError("Pick a permission from the list.")
	return SCOPES[scope]


def _preset(group: str) -> set[str] :
	return {scope.name for scope in SCOPES.values() if group in scope.presets}


def _join(items) -> str | None :
	return None if items is None else ",".join(str(item) for item in sorted(items))


def _current(by: discord.Member, group: str) -> Group :
	_owner_only(by)
	found = next((g for g in groups(by.guild.id) if g.name == group), None)
	if found is None :
		raise StaffGroupError(f"No role has the **{GROUPS[group]}** group yet. Start with `/staff group add`.")
	return found


def _update(by: discord.Member, group: str, text: str, **columns) -> str :
	return _change(by, text, StaffScopeTransactions().update_group, group, **columns)


def _change(by: discord.Member, text: str, write, *args, **columns) -> str :
	"""Every change ends here: the owner check again, the write, the log. Returns the reply."""
	_owner_only(by)
	try :
		write(by.guild.id, *args, **columns)
	finally :
		_cache.pop(by.guild.id, None)
	reply = f"Done: you {text}."
	if not log_change(by.guild, f"🛡️ {by.mention} {text}.") :
		reply += "\nThis isn't logged. Switch on the Logging module and pick a channel with `/logging channel`."
	return reply


# == Logging ==

def log_change(guild: discord.Guild, text: str) -> bool :
	"""Posts a staff group change to the moderation log. False if the server has no log for it."""
	logging.info(f"Staff groups changed in {guild.id}: {text}")
	return LogRouter.post(guild, LogCategory.MODERATION, LogEntry(text))
