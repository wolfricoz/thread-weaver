"""May the bot hand out this role? One answer for every feature that gives roles (runbook item 14-1).

- `cannot_give(role)`: Discord won't let the bot give it or take it away.
- `should_not_give(role)`: it holds a dangerous permission, so handing it out automatically gives away staff powers. The
  same goes for the Staff mode role and the role that approves staff mode (17), whatever their permissions are.
- `role_problem(role)`: both. For when a staff member picks who gets the role.
- `automatic_role_problem(role)`: also refuses every role that makes someone staff, by its staff group (03-1), its
  permissions, or its permissions in one channel. For roles that nobody decides about per member: role panels (05),
  the AddRole action (06) and booster perks (16). A feature that is meant to give staff roles uses role_problem().

Ask when the role is picked and again when it's given: its permissions and place in the list can change in between.
Each returns a sentence for staff, or None if there's no problem. Role names in it can't ping.
"""
import discord

from classes.kernel import StaffScopes
from classes.permissions.Dangerous import DANGEROUS_PERMISSIONS, dangerous_in
from classes.staffmode import Settings as StaffModeSettings
from classes.support.PermissionNotice import humanize_permission
from project.data import BOT_NAME


def safe_name(name: str) -> str :
	"""A role, member or channel name for in a message: no pings, no formatting."""
	return discord.utils.escape_mentions(discord.utils.escape_markdown(name))


def cannot_give(role: discord.Role) -> str | None :
	name, me = f"**{safe_name(role.name)}**", role.guild.me
	if role.is_default() :
		return "Everyone already has the @\u200beveryone role, so it can't be given or taken away."
	if role.managed :
		return f"{name} belongs to a bot, an integration or server boosting, so only Discord can give it."
	if not me.guild_permissions.manage_roles :
		return f"{BOT_NAME} needs the **Manage Roles** permission to give {name}."
	if role >= me.top_role :
		return (f"{name} is not below {BOT_NAME}'s highest role. Drag **{safe_name(me.top_role.name)}** above it in "
		        f"**Server Settings → Roles**.")
	return None


def should_not_give(role: discord.Role) -> str | None :
	if why := StaffModeSettings.reserved(role) :
		return f"**{safe_name(role.name)}** can't be handed out automatically: {why}."
	dangerous = dangerous_in(role.permissions)
	if not dangerous :
		return None
	return (f"**{safe_name(role.name)}** has permissions that are too powerful to hand out automatically: "
	        f"{', '.join(humanize_permission(name) for name in dangerous)}.")


def role_problem(role: discord.Role) -> str | None :
	return cannot_give(role) or should_not_give(role)


def outranks(by: discord.Member, role: discord.Role) -> bool :
	"""Whether this member may hand out the role: it's below their own highest role, or they own the server."""
	return by.id == by.guild.owner_id or role < by.top_role


def automatic_role_problem(role: discord.Role, so: str = "it can't be handed out automatically") -> str | None :
	"""role_problem(), and nothing that makes someone staff. `so` ends the sentence: what can't be done with the role."""
	if why := role_problem(role) :
		return why
	name = f"**{safe_name(role.name)}**"
	if any(group.role_id == role.id for group in StaffScopes.groups(role.guild.id)) :
		return f"{name} has a staff group, so {so}."
	# Without staff groups, a permission that stands for a scope makes someone staff for the bot.
	powerful = sorted({*DANGEROUS_PERMISSIONS, *(p for scope in StaffScopes.SCOPES.values() for p in scope.permissions)})

	def held(permissions: discord.Permissions) -> str :
		return ", ".join(humanize_permission(p) for p in powerful if getattr(permissions, p))

	if found := held(role.permissions) :
		return f"{name} has staff permissions, so {so}: {found}."
	for channel in role.guild.channels :
		allowed, _ = channel.overwrites_for(role).pair()
		if found := held(allowed) :
			return f"{name} has staff permissions in {channel.mention}, so {so}: {found}."
	return None
