"""The Staff mode role: the bot makes it, and keeps it to the permissions the owner chose (runbook item 17-1).

- It never has Administrator, which would go past protected channels: Settings.permissions() only knows channel
  permissions. If someone changes the role by hand, that is put back (keep()).
- It stays at the bottom of the role list. Its place says nothing about what it can do in a channel, but with Manage Roles
  someone can manage every role below their highest one: at the bottom, staff mode never adds to that.
- The bot can only hand out permissions that it has itself. If it lacks one, nobody gets staff mode until that's fixed.
"""
import logging

import discord

from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions import Overrides
from classes.permissions.Roles import cannot_give
from classes.safety.Background import queued
from classes.staffmode import Settings
from classes.staffmode.Settings import StaffModeError
from classes.support.PermissionNotice import humanize_permission
from project.data import BOT_NAME


def role(guild: discord.Guild) -> discord.Role | None :
	"""The role, if the bot made one and it still exists."""
	return guild.get_role(Settings.role_id(guild.id) or 0)


def lacking(guild: discord.Guild) -> list[str] :
	"""Permissions the role should have and the bot can't give, because it doesn't have them."""
	mine = guild.me.guild_permissions
	if mine.administrator :
		return []
	return Overrides.names_of(Settings.permissions(guild.id).value & ~mine.value)


def _bot_problem(guild: discord.Guild) -> str | None :
	if not guild.me.guild_permissions.manage_roles :
		return f"{BOT_NAME} needs the **Manage Roles** permission to make and give the Staff mode role."
	if names := lacking(guild) :
		return (f"I can only give permissions that I have myself. {BOT_NAME} needs "
		        f"{', '.join(f'**{humanize_permission(name)}**' for name in names)} on the server, or choose other permissions "
		        f"with `/staffmode permissions`.")
	return None


def problem(guild: discord.Guild) -> str | None :
	"""Why nobody can get the role now, for staff. None if everything is right."""
	found = role(guild)
	if found is None :
		return "There is no Staff mode role, or someone deleted it. The server owner can make it with `/staffmode setup`."
	return cannot_give(found) or _bot_problem(guild)


async def ready(guild: discord.Guild) -> discord.Role :
	"""The role with exactly the permissions it should have. Makes it if there is none. Raises StaffModeError.

	Waits for the queue, so never await this in a queued task."""
	if why := _bot_problem(guild) :
		raise StaffModeError(why)
	found = role(guild)
	try :
		if found is None :
			found = await queued(guild.create_role(name=Settings.ROLE_NAME, permissions=Settings.permissions(guild.id),
			                                       hoist=False, mentionable=False, reason="Staff mode was set up"))
			Settings.save_state(guild.id, role_id=found.id)
	except (*DISCORD_ERRORS, TimeoutError) as e :
		logging.warning(f"Staff mode: the role of {guild.id} couldn't be made: {type(e).__name__}")
		raise StaffModeError("Discord didn't let me make the Staff mode role. Check that I have **Manage Roles** and that the "
		                     "server has room for another role, then try again.") from None
	if why := cannot_give(found) :
		raise StaffModeError(why)
	if not await keep(guild) :
		raise StaffModeError("Discord didn't let me set the permissions of the Staff mode role, so nobody gets it. Try again "
		                     "in a moment.")
	return found


async def keep(guild: discord.Guild) -> bool :
	"""Puts the role's permissions back to what they should be. Returns whether they are right now."""
	found, wanted = role(guild), Settings.permissions(guild.id)
	if found is None :
		return False
	if found.permissions == wanted :
		return True
	try :
		changed = await queued(found.edit(permissions=wanted, reason="Staff mode: only the chosen permissions"))
	except (*DISCORD_ERRORS, TimeoutError) as e :
		logging.warning(f"Staff mode: the role of {guild.id} couldn't be changed: {type(e).__name__}")
		return False
	return changed is None or changed.permissions == wanted
