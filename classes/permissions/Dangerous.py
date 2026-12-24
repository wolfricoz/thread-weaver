"""The one list of dangerous permissions (section 14, runbook item 14-1).

A role or override with one of these can take over, empty or flood a server. Used by anti-nuke (03-8), role panels
(05-2), the action runner (06-3), booster perks (16-2) and the permission check (11-2): never copy it.
The same list as AgeVerifier's DANGEROUS_ROLE_PERMISSIONS; change them together.

powerful_roles() and describe_roles() are the scan of a server (14-6): which roles have them, and how many members.
"""
from dataclasses import dataclass

import discord

from classes.support.PermissionNotice import humanize_permission

DANGEROUS_PERMISSIONS = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
                         "ban_members", "kick_members", "moderate_members", "mention_everyone")


def dangerous_in(permissions: discord.Permissions) -> list[str] :
	"""The dangerous permissions in a set, as discord.py names (empty if there are none)."""
	return [name for name in DANGEROUS_PERMISSIONS if getattr(permissions, name)]


def newly_dangerous(before: discord.Permissions, after: discord.Permissions) -> list[str] :
	"""The dangerous permissions a change adds, for anti-nuke's watch on role edits."""
	had = dangerous_in(before)
	return [name for name in dangerous_in(after) if name not in had]


def is_dangerous(role: discord.Role) -> bool :
	return bool(dangerous_in(role.permissions))


@dataclass(frozen=True)
class PowerfulRole :
	"""A role with dangerous permissions, and how many members have it."""
	role: discord.Role
	permissions: tuple[str, ...]
	members: int

	@property
	def text(self) -> str :
		"""One line for staff. The role is a mention, so send it without pings."""
		who = "**Everyone**" if self.role.is_default() else self.role.mention
		# Administrator includes all the others.
		names = ["administrator"] if "administrator" in self.permissions else self.permissions
		bot = " (a bot's own role)" if self.role.is_bot_managed() else ""
		return (f"{who}{bot}: {', '.join(humanize_permission(name) for name in names)} "
		        f"({self.members} member{'' if self.members == 1 else 's'})")


def powerful_roles(guild: discord.Guild) -> list[PowerfulRole] :
	"""Every role with a dangerous permission, highest first."""
	return [PowerfulRole(role, tuple(found), (guild.member_count or 0) if role.is_default() else len(role.members))
	        for role in reversed(guild.roles) if (found := dangerous_in(role.permissions))]


def describe_roles(guild: discord.Guild, most: int | None = None) -> list[str] :
	"""The scan as lines for staff; `most` leaves out the lowest ones and says how many."""
	found = powerful_roles(guild)
	lines = [f"- {role.text}" for role in found[:most]]
	if len(lines) < len(found) :
		lines.append(f"- … and {len(found) - len(lines)} more. `/config permissioncheck` lists them all.")
	return lines
