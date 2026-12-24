"""Staff mode's settings, read with their limits (section 17, runbook item 17-1).

Staff don't carry dangerous permissions all day. When they need them they ask for staff mode, and get the Staff mode role
for a set time. This file only reads; the owner changes things through Setup.py.

The settings are `config` keys, and the dashboard writes those itself. So a stored value is never trusted:
- The delete cap is 1 to 10 deletions in 5 to 1440 minutes. Anything else, also 0, is the default. It is never off.
- The waiting period for approvers is at least 24 hours, and never shorter than the longest one that was ever set. That is
  kept in staff_mode_state, where only the bot writes.
- The Staff mode role's permissions are channel permissions only, so never Administrator or Manage Server.
- Approval is needed unless the setting says it isn't and the owner said so to the bot (staff_mode_state again).
- @everyone can never ask for staff mode.
- The role's ID isn't a setting at all (staff_mode_state): the bot only hands out the role it made.
- An approver who was added past the owner has to wait like someone who just got the approver role (ApproverGuards.py).

This file imports nothing from the other staff mode files, so classes/permissions/Roles.py can use it.
"""
import logging
from datetime import timedelta

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Modules
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.permissions.Overrides import bits
from database.database import StaffModeState
from database.transactions.StaffModeTransactions import StaffModeTransactions
from resources.configs.ConfigMapping import ConfigMapping

ROLE_NAME = "Staff mode"
# The durations staff choose from, in minutes.
DURATIONS = {15 : "15 minutes", 60 : "1 hour", 240 : "4 hours"}
DEFAULT_CAP, MAX_CAP = 2, 10
DEFAULT_WINDOW, MIN_WINDOW, MAX_WINDOW = 10, 5, 1440
MIN_WAITING, MAX_WAITING = 24, 720
MAX_REQUESTERS, MAX_APPROVERS, MAX_PROTECTED = 10, 10, 50
NAMED = 0  # staff_mode_approver_grants.role_id for a member on the list, instead of someone with the approver role

# What the Staff mode role can do. A server's own permission template (/permissions template) can be used too.
PRESETS = {
	"channels"                           : bits("manage_channels"),
	"channels and permissions"           : bits("manage_channels", "manage_roles"),
	"channels, permissions and webhooks" : bits("manage_channels", "manage_roles", "manage_webhooks"),
}
DEFAULT_PRESET = "channels"
ALLOWED = discord.Permissions.all_channel().value
# Strict mode leaves these out: with Manage Permissions in a channel, someone can give themselves Manage Channels there.
NOT_IN_STRICT = bits("manage_channels", "manage_roles")

# What is in staff_mode_state, which is read for every role that anyone is given.
_state: dict[int, StaffModeState | None] = {}


class StaffModeError(Exception) :
	"""Why something wasn't done. The message is for whoever asked."""


def reset() -> None :
	"""Forgets what is in memory. For tests."""
	_state.clear()


def _whole(guild_id: int, key: str) -> int | None :
	"""A whole number as stored: get_key() turns 0 and 1 into False and True."""
	value = str(ConfigData().get_guild(guild_id).get(key) or "").strip()
	return int(value) if value.isdecimal() and value.isascii() else None


def _between(value: int | None, least: int, most: int, default: int) -> int :
	return value if value is not None and least <= value <= most else default


# == What the bot keeps ==

def state(guild_id: int) -> StaffModeState | None :
	if guild_id not in _state :
		_state[guild_id] = StaffModeTransactions().state(guild_id)
	return _state[guild_id]


def save_state(guild_id: int, **columns) -> None :
	try :
		StaffModeTransactions().save_state(guild_id, **columns)
	finally :
		_state.pop(guild_id, None)


def role_id(guild_id: int) -> int | None :
	"""The Staff mode role's ID. None if there is none, or if it can't be read."""
	try :
		found = state(guild_id)
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: what is kept for {guild_id} can't be read: {type(e).__name__}")
		return None
	return found.role_id if found else None


# == Settings ==

def is_on(guild_id: int) -> bool :
	return Modules.is_enabled(guild_id, Modules.SAFETY) and ConfigData().get_toggle(guild_id, ConfigMapping.STAFFMODE_ENABLED)


def requesters(guild_id: int) -> set[int] :
	"""The roles that may ask for staff mode."""
	return ConfigData().get_id_list(guild_id, ConfigMapping.STAFFMODE_REQUESTERS) - {guild_id}


def needs_approval(guild_id: int) -> bool :
	if not ConfigData().get_toggle(guild_id, ConfigMapping.STAFFMODE_APPROVAL, "DISABLED", "ENABLED") :
		return True
	kept = state(guild_id)
	return not (kept and kept.approval_off)


def approvers(guild_id: int) -> set[int] :
	"""The members the owner named. The owner can always approve."""
	return ConfigData().get_id_list(guild_id, ConfigMapping.STAFFMODE_APPROVERS)


def approver_role(guild_id: int) -> int | None :
	return _whole(guild_id, ConfigMapping.STAFFMODE_APPROVER_ROLE) or None


def waiting_hours(guild_id: int) -> int :
	"""How long someone has to have the approver role before they can approve."""
	kept = state(guild_id)
	return max(MIN_WAITING, kept.waiting_hours if kept else 0,
	           min(_whole(guild_id, ConfigMapping.STAFFMODE_WAITING_HOURS) or 0, MAX_WAITING))


def cap(guild_id: int) -> int :
	"""How many channels, roles and webhooks someone can delete within the window. One more ends their staff mode."""
	return _between(_whole(guild_id, ConfigMapping.STAFFMODE_CAP), 1, MAX_CAP, DEFAULT_CAP)


def window(guild_id: int) -> timedelta :
	return timedelta(minutes=_between(_whole(guild_id, ConfigMapping.STAFFMODE_CAP_MINUTES), MIN_WINDOW, MAX_WINDOW,
	                                  DEFAULT_WINDOW))


def maximum(guild_id: int) -> int :
	"""The longest someone can ask for at once, in minutes."""
	value = _whole(guild_id, ConfigMapping.STAFFMODE_MAX_MINUTES)
	return value if value in DURATIONS else 60


def durations(guild_id: int) -> dict[int, str] :
	return {minutes : label for minutes, label in DURATIONS.items() if minutes <= maximum(guild_id)}


def strict_chosen(guild_id: int) -> bool :
	"""Whether the owner chose strict mode. It keeps its limits when the server's premium ends: nobody gets more then."""
	return ConfigData().get_toggle(guild_id, ConfigMapping.STAFFMODE_STRICT)


def strict(guild_id: int) -> bool :
	"""Whether channels can be deleted with /staffmode delete."""
	return strict_chosen(guild_id) and AccessControl().is_premium(guild_id)


def permissions(guild_id: int) -> discord.Permissions :
	"""What the Staff mode role should be able to do: channel permissions only, whatever is stored."""
	value = (_whole(guild_id, ConfigMapping.STAFFMODE_PERMISSIONS) or 0) & ALLOWED or PRESETS[DEFAULT_PRESET]
	return discord.Permissions(value & ~NOT_IN_STRICT if strict_chosen(guild_id) else value)


def protected(guild_id: int) -> set[int] :
	"""The channels and categories that staff mode can't touch."""
	return ConfigData().get_id_list(guild_id, ConfigMapping.STAFFMODE_PROTECTED)


def channel(guild: discord.Guild) -> discord.TextChannel | None :
	"""Where requests are posted, if the server has a channel for it."""
	found = guild.get_channel(_whole(guild.id, ConfigMapping.STAFFMODE_CHANNEL) or 0)
	return found if isinstance(found, discord.TextChannel) else None


# == Roles that others must not hand out ==

def watched(guild_id: int) -> set[int] :
	"""Roles that anti-nuke watches, whatever their permissions are: whoever gives one hands out power."""
	return {found for found in (role_id(guild_id), approver_role(guild_id)) if found}


def reserved(role: discord.Role) -> str | None :
	"""Why other features can't hand out, rename or use this role, or None. Without the role's name."""
	guild_id = role.guild.id
	if role.id == role_id(guild_id) :
		return "it's the Staff mode role, which only a staff mode session gives"
	if role.id == approver_role(guild_id) :
		return "whoever has it can approve staff mode"
	return None
