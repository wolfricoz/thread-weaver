"""The one list of dangerous permissions (section 14, runbook item 14-1).

A role or override with one of these can take over, empty or flood a server. Used by anti-nuke (03-8), role panels
(05-2), the action runner (06-3), booster perks (16-2) and the permission check (11-2): never copy it.
The same list as AgeVerifier's DANGEROUS_ROLE_PERMISSIONS; change them together.
"""
import discord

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
