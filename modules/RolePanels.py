"""/rolepanel: staff build role panels, where members pick their own roles (section 05).

The rules are in classes/roles/RolePanels.py, what members' clicks do in classes/roles/RolePicks.py.
"""
from contextlib import asynccontextmanager

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, Cog, GroupCog

from classes.kernel import Modules, StaffScopes
from classes.kernel.Modules import ROLES, ModuleCog
from classes.kernel.Queue import Queue
from classes.permissions.Roles import safe_name
from classes.roles import RolePanels
from classes.roles.RolePanels import PanelError
from classes.roles.RolePicks import (BUTTONS, MODES, NORMAL, OPTION_GONE, REQUIRED_GONE, STYLES, panel_problem, say,
                                     tell_staff)
from classes.support.Transformers import TextChannelOption
from database.database import RolePanelOptions, RolePanels as Panel
from database.transactions.RolePanelTransactions import RolePanelTransactions

PAGE = 1900
SCOPE = StaffScopes.ROLE_PANELS
STYLE_CHOICES = [Choice(name=label, value=name) for name, label in STYLES.items()]
MODE_CHOICES = [Choice(name=label, value=name) for name, label in MODES.items()]
Title = app_commands.Range[str, 1, 200]
Description = app_commands.Range[str, 1, 2000]
Limit = app_commands.Range[int, 1, 25]


@asynccontextmanager
async def _refusals(interaction: discord.Interaction) :
	"""Answers a refused change with its reason."""
	try :
		yield
	except PanelError as refused :
		await say(interaction, str(refused))


def _find(interaction: discord.Interaction, value: str) -> Panel :
	"""The panel picked from the list. A staff group limited to channels can only change the panels in them."""
	panel = RolePanelTransactions().get(int(value)) if value.isascii() and value.isdecimal() and len(value) < 19 else None
	if panel is None or panel.server_id != interaction.guild.id :
		raise PanelError("Pick a panel from the list.")
	channel = interaction.guild.get_channel(panel.channel_id)
	if not StaffScopes.has_scope(interaction.user, SCOPE, channel) :
		raise PanelError(f"You can't change panels in <#{panel.channel_id}>.")
	return panel


async def _panels(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's panels. Discord also asks for members who may not use the command."""
	if interaction.guild is None or not StaffScopes.has_scope(interaction.user, SCOPE, interaction.channel) :
		return []
	found = [Choice(name=f"#{panel.id} {panel.title}"[:100], value=str(panel.id))
	         for panel in RolePanelTransactions().for_server(interaction.guild.id)]
	return [choice for choice in found if current.lower() in choice.name.lower()][:25]


async def _options(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the roles on the chosen panel, also the ones that were deleted from the server."""
	try :
		panel = _find(interaction, str(interaction.namespace.panel or ""))
	except PanelError :
		return []
	found = [Choice(name=option.label, value=str(option.id)) for option in RolePanelTransactions().options(panel.id)]
	return [choice for choice in found if current.lower() in choice.name.lower()][:25]


async def _pages(interaction: discord.Interaction, lines: list[str]) -> None :
	pages = [""]
	for line in lines :
		if len(pages[-1]) + len(line) > PAGE :
			pages.append("")
		pages[-1] += f"{line}\n"
	for page in pages :
		await say(interaction, page)


def _option_line(guild: discord.Guild, option: RolePanelOptions) -> str :
	role = guild.get_role(option.role_id)
	why = "this role was deleted" if role is None else panel_problem(role)
	shown = safe_name(option.label) if role is None else role.mention
	return f"{option.position}. {option.emoji or ''} {shown}" + (f"\n    ⚠️ Members can't get it: {why}" if why else "")


@app_commands.guild_only()
class RolePanelCommands(ModuleCog, GroupCog, name="rolepanel", description="Panels where members pick their own roles") :
	"""Build panels where members pick their own roles with buttons or a dropdown."""
	module = ROLES

	role = app_commands.Group(name="role", description="The roles on a panel")

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="create", description="Make a role panel")
	@app_commands.describe(title="The title of the panel", description="The text under it; type \\n for a new line",
	                       style="Buttons or a dropdown (default: buttons)", mode="How picking works (default: normal)",
	                       limit="How many of the roles a member can have; only for the mode Limit",
	                       required_role="Only members with this role can use the panel",
	                       channel="Where it will be posted (default: here)")
	@app_commands.choices(style=STYLE_CHOICES, mode=MODE_CHOICES)
	@StaffScopes.require_scope(SCOPE)
	async def create(self, interaction: discord.Interaction, title: Title, description: Description = "",
	                 style: Choice[str] | None = None, mode: Choice[str] | None = None, limit: Limit | None = None,
	                 required_role: discord.Role | None = None, channel: TextChannelOption | None = None) :
		"""
		Makes a panel. Add roles to it with `/rolepanel role add`, then post it with `/rolepanel post`.

		Modes:
		- Normal: pick a role to get it, pick it again to lose it
		- One role: picking another one swaps it
		- Limit: at most a number of the panel's roles
		- Add only: members can't remove the roles here
		- Remove only: members can only remove the roles here

		With a required role, only members who have that role can use the panel, in any mode.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		async with _refusals(interaction) :
			channel = channel or interaction.channel
			if not isinstance(channel, discord.TextChannel) :
				raise PanelError("Pick a text channel with `channel`.")
			if not StaffScopes.has_scope(interaction.user, SCOPE, channel) :
				raise PanelError(f"You can't make panels in {channel.mention}.")
			panel = RolePanels.create(interaction.user, channel, title, description, style.value if style else BUTTONS,
			                          mode.value if mode else NORMAL, limit, required_role)
			await say(interaction, f"Made {RolePanels.name_of(panel)}. Add roles with `/rolepanel role add`, then post it in "
			                       f"{channel.mention} with `/rolepanel post`.")

	@app_commands.command(name="edit", description="Change a role panel's text, style or mode")
	@app_commands.describe(panel="The panel", title="The title of the panel",
	                       description="The text under it; type \\n for a new line", style="Buttons or a dropdown",
	                       mode="How picking works", limit="How many of the roles a member can have; only for the mode Limit",
	                       required_role="Only members with this role can use the panel; @everyone for no such role")
	@app_commands.choices(style=STYLE_CHOICES, mode=MODE_CHOICES)
	@app_commands.autocomplete(panel=_panels)
	@StaffScopes.require_scope(SCOPE)
	async def edit(self, interaction: discord.Interaction, panel: str, title: Title | None = None,
	               description: Description | None = None, style: Choice[str] | None = None,
	               mode: Choice[str] | None = None, limit: Limit | None = None,
	               required_role: discord.Role | None = None) :
		"""
		Changes what you fill in and keeps the rest. The posted panel is updated. Members keep the roles they have, also when
		the new mode allows fewer. If the panel has a role that isn't below your highest role, you can't change it.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with _refusals(interaction) :
			found = _find(interaction, panel)
			RolePanels.edit(interaction.user, found, title, description, style.value if style else None,
			                mode.value if mode else None, limit, required_role)
			await self._changed(interaction, found, "Changed the panel.")

	@app_commands.command(name="post", description="Post a role panel, or move it to another channel")
	@app_commands.describe(panel="The panel", channel="Where to post it (default: the channel it was made for)")
	@app_commands.autocomplete(panel=_panels)
	@StaffScopes.require_scope(SCOPE)
	async def post(self, interaction: discord.Interaction, panel: str, channel: TextChannelOption | None = None) :
		"""
		Posts the panel. If it was posted before, the old message is removed. You need to be able to post in the channel
		yourself, and every role on the panel has to be below your highest role.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with _refusals(interaction) :
			await say(interaction, await RolePanels.post(interaction.user, _find(interaction, panel), channel))

	@app_commands.command(name="delete", description="Delete a role panel and its message")
	@app_commands.describe(panel="The panel")
	@app_commands.autocomplete(panel=_panels)
	@StaffScopes.require_scope(SCOPE)
	async def delete(self, interaction: discord.Interaction, panel: str) :
		"""
		Deletes the panel and its posted message. Members keep the roles they picked.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with _refusals(interaction) :
			await say(interaction, await RolePanels.delete(interaction.user, _find(interaction, panel)))

	@app_commands.command(name="list", description="Show the role panels, or the roles on one")
	@app_commands.describe(panel="A panel, to see its roles")
	@app_commands.autocomplete(panel=_panels)
	@StaffScopes.require_scope(SCOPE)
	async def list_panels(self, interaction: discord.Interaction, panel: str | None = None) :
		"""
		Lists the server's panels and where they are. Pick a panel to see its roles, and which ones members can't get and why.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with _refusals(interaction) :
			if panel is None :
				lines = [self._line(found) for found in RolePanelTransactions().for_server(interaction.guild.id)]
				await _pages(interaction, lines or ["This server has no role panels. Make one with `/rolepanel create`."])
				return
			found = _find(interaction, panel)
			options = RolePanelTransactions().options(found.id)
			await _pages(interaction, [self._line(found), *(_option_line(interaction.guild, option) for option in options)])

	@role.command(name="add", description="Put a role on a panel, or change how it looks there")
	@app_commands.describe(panel="The panel", role="The role", label="The text on the button (default: the role's name)",
	                       emoji="A standard emoji, or one of this server's", description="A short explanation of the role",
	                       position="Its place on the panel, from 1 (default: last)")
	@app_commands.autocomplete(panel=_panels)
	@StaffScopes.require_scope(SCOPE)
	async def add_role(self, interaction: discord.Interaction, panel: str, role: discord.Role,
	                   label: app_commands.Range[str, 1, 80] | None = None,
	                   emoji: app_commands.Range[str, 1, 100] | None = None,
	                   description: app_commands.Range[str, 1, 100] | None = None,
	                   position: app_commands.Range[int, 1, 25] | None = None) :
		"""
		Puts a role on the panel, up to 25. For a role that is already on it, this changes what you fill in. The posted panel is
		updated.

		The role has to be below your highest role and below the bot's. Roles with staff permissions or a staff group can't be
		on a panel. This is checked again whenever a member picks the role.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with _refusals(interaction) :
			found = _find(interaction, panel)
			new = RolePanels.put_role(interaction.user, found, role, label, emoji, description, position)
			await self._changed(interaction, found, f"{'Added' if new else 'Changed'} {role.mention}.")

	@role.command(name="remove", description="Take a role off a panel")
	@app_commands.describe(panel="The panel", role="The role to take off")
	@app_commands.autocomplete(panel=_panels, role=_options)
	@StaffScopes.require_scope(SCOPE)
	async def remove_role(self, interaction: discord.Interaction, panel: str, role: str) :
		"""
		Takes a role off the panel, also one that was deleted from the server. Members keep the role if they have it.

		Permissions:
		- Manage Roles, or a staff group that can build role panels
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with _refusals(interaction) :
			found = _find(interaction, panel)
			option = next((o for o in RolePanelTransactions().options(found.id) if str(o.id) == role), None)
			if option is None :
				raise PanelError("Pick a role from the list.")
			RolePanels.drop_role(interaction.user, found, option)
			await self._changed(interaction, found, f"Took **{safe_name(option.label)}** off the panel.")

	@staticmethod
	def _line(panel: Panel) -> str :
		where = f"https://discord.com/channels/{panel.server_id}/{panel.channel_id}/{panel.message_id}" if panel.message_id \
			else f"not posted yet, meant for <#{panel.channel_id}>"
		mode = MODES[panel.mode].partition(":")[0] + (f" of {panel.max_roles}" if panel.max_roles else "")
		needs = f", needs <@&{panel.required_role_id}>" if panel.required_role_id else ""
		return f"- {RolePanels.name_of(panel)}: {STYLES[panel.style]}, {mode}{needs}. {where}"

	@staticmethod
	async def _changed(interaction: discord.Interaction, panel: Panel, text: str) -> None :
		await say(interaction, f"{text} {await RolePanels.refresh(interaction.guild, panel.id)}")

	@Cog.listener("on_guild_role_delete")
	async def on_guild_role_delete(self, role: discord.Role) -> None :
		"""Shows the role as unavailable on its panels, and tells staff."""
		if not Modules.is_enabled(role.guild.id, ROLES) :
			return
		for panel in RolePanelTransactions().with_role(role.guild.id, role.id) :
			Queue().add(RolePanels.refresh(role.guild, panel.id))
			tell_staff(role.guild, panel, role.id, REQUIRED_GONE if panel.required_role_id == role.id
			           else OPTION_GONE.format(name=safe_name(role.name)))


async def setup(bot: Bot) :
	await bot.add_cog(RolePanelCommands(bot))
