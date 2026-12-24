"""May the bot hand out this role? One answer for every feature that gives roles (runbook item 14-1).

- `cannot_give(role)`: Discord won't let the bot give it or take it away.
- `should_not_give(role)`: it holds a dangerous permission, so handing it out automatically gives away staff powers.
- `role_problem(role)`: both. Role panels (05), autoresponder actions (06) and booster perks (16) use this one, when
  the role is picked and again when it's given: its permissions and place in the list can change in between.

Each returns a sentence for staff, or None if there's no problem. Role names in it can't ping.
"""
import discord

from classes.permissions.Dangerous import dangerous_in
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
	dangerous = dangerous_in(role.permissions)
	if not dangerous :
		return None
	return (f"**{safe_name(role.name)}** has permissions that are too powerful to hand out automatically: "
	        f"{', '.join(humanize_permission(name) for name in dangerous)}.")


def role_problem(role: discord.Role) -> str | None :
	return cannot_give(role) or should_not_give(role)
