"""/staff group: the server owner decides which roles are staff, what they may do with the bot, and where.

The rules, the owner check and the logging live in classes/kernel/StaffScopes.py.
"""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response

from classes.kernel import StaffScopes
from classes.kernel.Modules import MODERATION, ModuleCog
from classes.kernel.StaffScopes import GROUPS, SCOPES, StaffGroupError
from classes.support.Transformers import StaffChannelOption

PAGE = 1900
GROUP_CHOICES = [Choice(name=label, value=name) for name, label in GROUPS.items()]


async def _reply(interaction: discord.Interaction, change, *args) -> None :
	"""Runs a change and answers with its result, or with why it was refused."""
	try :
		text = change(interaction.user, *args)
	except StaffGroupError as refused :
		text = str(refused)
	await send_response(interaction, text, ephemeral=True)


async def _scopes(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the bot's staff permissions."""
	found = [Choice(name=f"{scope.label} ({scope.name})"[:100], value=scope.name) for scope in SCOPES.values()]
	return [choice for choice in found if current.lower() in choice.name.lower()][:25]


def overview(guild_id: int) -> list[str] :
	"""One line per fact about each group, for /staff group list."""
	mapped = StaffScopes.groups(guild_id)
	lines = []
	for name, label in GROUPS.items() :
		roles = [group for group in mapped if group.name == name]
		if not roles :
			continue
		can = [scope.label for scope in SCOPES.values() if scope.name in roles[0].scopes]
		cannot = [scope.label for scope in SCOPES.values() if scope.name not in roles[0].scopes]
		channels = roles[0].channels
		lines += [f"### {label}", f"Roles: {', '.join(f'<@&{group.role_id}> (`{group.role_id}`)' for group in roles)}",
		          f"Can: {', '.join(can) or 'nothing'}"]
		if cannot :
			lines.append(f"Can't: {', '.join(cannot)}")
		lines.append("Where: " + ("every channel" if channels is None else
		                          ", ".join(f"<#{channel}>" for channel in sorted(channels)) or "nowhere"))
	return lines


@app_commands.guild_only()
class StaffCommands(ModuleCog, GroupCog, name="staff", description="Staff groups and what they may do") :
	"""Decide which roles are staff, what they may do with the bot, and where."""
	module = MODERATION

	group = app_commands.Group(name="group", description="Which roles are staff, and what they may do")

	def __init__(self, bot: Bot) :
		self.bot = bot

	@group.command(name="add", description="Give a role a staff group")
	@app_commands.describe(group="The staff group", role="The role that gets it")
	@app_commands.choices(group=GROUP_CHOICES)
	async def add(self, interaction: discord.Interaction, group: Choice[str], role: discord.Role) :
		"""
		Members with the role may then use what the group allows. A role has one group; adding it to another moves it.

		Without staff groups, Discord permissions such as Manage Messages decide who is staff. From the first group on, only
		the server owner and roles with a group count, even while the Moderation module is off. Only `/permissions` stays
		open to Administrators. Anyone who can hand out the role can hand out its staff group too.

		Permissions:
		- Server owner
		"""
		await _reply(interaction, StaffScopes.set_role, group.value, role)

	@group.command(name="remove", description="Take a role's staff group away")
	@app_commands.describe(role="The role", role_id="Its ID, if the role was deleted")
	async def remove(self, interaction: discord.Interaction, role: discord.Role | None = None,
	                 role_id: str | None = None) :
		"""
		Without any staff group left, Discord permissions such as Manage Messages decide who is staff again. Deleting a role
		on Discord doesn't remove its group here.

		Permissions:
		- Server owner
		"""
		chosen = role.id if role else int(role_id) if role_id and role_id.strip().isdecimal() else 0
		await _reply(interaction, StaffScopes.remove_role, chosen)

	@group.command(name="allow", description="Let a staff group do something")
	@app_commands.describe(group="The staff group", permission="What it may do")
	@app_commands.choices(group=GROUP_CHOICES)
	@app_commands.autocomplete(permission=_scopes)
	async def allow(self, interaction: discord.Interaction, group: Choice[str], permission: str) :
		"""
		Adds a permission to the group. New features aren't given to existing groups by themselves; allow them here.

		Permissions:
		- Server owner
		"""
		await _reply(interaction, StaffScopes.allow, group.value, permission)

	@group.command(name="deny", description="Stop a staff group from doing something")
	@app_commands.describe(group="The staff group", permission="What it may no longer do")
	@app_commands.choices(group=GROUP_CHOICES)
	@app_commands.autocomplete(permission=_scopes)
	async def deny(self, interaction: discord.Interaction, group: Choice[str], permission: str) :
		"""
		Takes a permission from the group.

		Permissions:
		- Server owner
		"""
		await _reply(interaction, StaffScopes.deny, group.value, permission)

	@group.command(name="reset", description="Give a staff group its default permissions back")
	@app_commands.describe(group="The staff group")
	@app_commands.choices(group=GROUP_CHOICES)
	async def reset(self, interaction: discord.Interaction, group: Choice[str]) :
		"""
		Undoes every allow and deny, and adds new features the group has by default. Its roles and channels stay.

		Permissions:
		- Server owner
		"""
		await _reply(interaction, StaffScopes.reset, group.value)

	@group.command(name="limit", description="Let a staff group work only in the channels you pick")
	@app_commands.describe(group="The staff group", channel="A channel, or a category for all its channels")
	@app_commands.choices(group=GROUP_CHOICES)
	async def limit(self, interaction: discord.Interaction, group: Choice[str], channel: StaffChannelOption) :
		"""
		The first channel limits the group to it; run it again to add more. A channel includes its threads and posts.

		Permissions:
		- Server owner
		"""
		await _reply(interaction, StaffScopes.limit, group.value, channel)

	@group.command(name="unlimit", description="Take a channel off a staff group's list, or let it work everywhere")
	@app_commands.describe(group="The staff group", channel="The channel to take off (default: work everywhere)")
	@app_commands.choices(group=GROUP_CHOICES)
	async def unlimit(self, interaction: discord.Interaction, group: Choice[str],
	                  channel: StaffChannelOption | None = None) :
		"""
		With a channel, the group no longer works there. Without one, it works in every channel again.

		Permissions:
		- Server owner
		"""
		await _reply(interaction, StaffScopes.unlimit, group.value, channel)

	@group.command(name="list", description="Show the staff groups, what they may do, and where")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def list_groups(self, interaction: discord.Interaction) :
		"""
		Shows each staff group with its roles, permissions and channels.

		Permissions:
		- Manage Server
		"""
		lines = overview(interaction.guild.id) or [
			"This server has no staff groups, so Discord permissions such as Manage Messages decide who is staff. "
			"The server owner can start with `/staff group add`."]
		pages = [""]
		for line in lines :
			if len(pages[-1]) + len(line) > PAGE :
				pages.append("")
			pages[-1] += f"{line}\n"
		await send_response(interaction, pages[0], ephemeral=True)
		for page in pages[1 :] :
			await interaction.followup.send(page, ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(StaffCommands(bot))
