"""/permissions: change the permissions of many channels at once, instead of one by one in Discord's settings.

Every command plans its changes and hands them to propose(): the dry run, the checks on what the person and the bot may
do, and the confirm button. The rules live in classes/permissions/.
"""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response

from classes.kernel.Modules import ModuleCog, SAFETY
from classes.kernel.StaffScopes import CHANGE_PERMISSIONS, require_scope
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import permission_template
from classes.permissions import Access, Templates
from classes.permissions.Overrides import with_inside
from classes.permissions.Roles import safe_name
from classes.permissions.Templates import BUILT_IN, NAME_LIMIT, TemplateError
from classes.permissions.Writer import PermissionWriter, TEMPLATE
from classes.support.Transformers import AnyChannelOption
from views.permissions.ConfirmChange import SILENT, propose
from views.permissions.TemplateLayout import TemplateLayout, describe

PAGE = 1900
TemplateName = app_commands.Range[str, 1, NAME_LIMIT]


def _names(interaction: discord.Interaction, current: str, built_in: bool) -> list[Choice[str]] :
	names = [*(BUILT_IN if built_in else ()), *(template.name for template in Templates.custom(interaction.guild.id))]
	return [Choice(name=name, value=name) for name in names if current.lower() in name.lower()][:25]


async def _any_template(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: built-in templates and the server's own."""
	return _names(interaction, current, built_in=True)


async def _own_template(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	return _names(interaction, current, built_in=False)


@app_commands.guild_only()
class PermissionCommands(ModuleCog, GroupCog, name="permissions", description="Change channel permissions in bulk") :
	"""Copy, set and undo channel permissions, with a preview before anything changes."""
	module = SAFETY

	template = app_commands.Group(name="template", description="Named sets of permissions to use on any channel")

	def __init__(self, bot: Bot) :
		self.bot = bot

	@template.command(name="create", description="Make a permission template of your own")
	@app_commands.describe(name="Its name", channel="Start with this channel's permissions (default: empty)")
	@require_scope(CHANGE_PERMISSIONS)
	async def template_create(self, interaction: discord.Interaction, name: TemplateName,
	                          channel: AnyChannelOption | None = None) :
		"""
		Opens an editor: pick who, pick permissions, and press Allow, Deny or Neutral. A template can hold everyone, the
		staff roles (`/staff group`) and single roles, but no members. A server can have 25 templates of its own.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		entries, note = {}, None
		try :
			name = Templates.check_new(interaction.guild.id, name)
		except TemplateError as refused :
			await send_response(interaction, str(refused), ephemeral=True)
			return
		if channel :
			if why := Access.outside(interaction.user, [channel]) :
				await send_response(interaction, why, ephemeral=True)
				return
			entries, left_out = Templates.from_channel(channel)
			if left_out :
				note = f"{left_out} left out: a template can't hold single members, or more than {Templates.MAX_ENTRIES} roles."
		await interaction.response.send_message(view=TemplateLayout(interaction.user, name, entries, note=note),
		                                        ephemeral=True, allowed_mentions=SILENT)

	@template.command(name="edit", description="Change one of your permission templates")
	@app_commands.describe(name="The template")
	@app_commands.autocomplete(name=_own_template)
	@require_scope(CHANGE_PERMISSIONS)
	async def template_edit(self, interaction: discord.Interaction, name: TemplateName) :
		"""
		Opens the editor. Channels the template was applied to before don't change; apply it again for that. The built-in
		templates can't be changed.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		try :
			found = Templates.get(interaction.guild.id, name)
		except TemplateError as refused :
			await send_response(interaction, str(refused), ephemeral=True)
			return
		await interaction.response.send_message(
			view=TemplateLayout(interaction.user, found.name, found.entries, found.id), ephemeral=True,
			allowed_mentions=SILENT)

	@template.command(name="delete", description="Delete one of your permission templates")
	@app_commands.describe(name="The template")
	@app_commands.autocomplete(name=_own_template)
	@require_scope(CHANGE_PERMISSIONS)
	async def template_delete(self, interaction: discord.Interaction, name: TemplateName) :
		"""
		Channels the template was applied to stay as they are.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		try :
			name = Templates.delete(interaction.guild.id, name)
		except TemplateError as refused :
			await send_response(interaction, str(refused), ephemeral=True)
			return
		LogRouter.post(interaction.guild, LogCategory.MODERATION,
		               permission_template(interaction.user.id, "deleted", name))
		await send_response(interaction, f"Deleted the template **{safe_name(name)}**.", ephemeral=True)

	@template.command(name="list", description="Show the permission templates and what they do")
	@require_scope(CHANGE_PERMISSIONS)
	async def template_list(self, interaction: discord.Interaction) :
		"""
		Shows the built-in templates and the server's own.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		lines = ["### Built in", *(f"- **{name}**: {text}" for name, text in BUILT_IN.items())]
		for own in Templates.custom(interaction.guild.id) :
			lines += [f"### {safe_name(own.name)}", *describe(interaction.guild, own.entries)]
		pages = [""]
		for line in lines :
			if len(pages[-1]) + len(line) > PAGE :
				pages.append("")
			pages[-1] += f"{line[:PAGE]}\n"
		await send_response(interaction, pages[0], ephemeral=True)
		for page in pages[1 :] :
			await interaction.followup.send(page, ephemeral=True)

	@template.command(name="apply", description="Use a permission template on a channel or category")
	@app_commands.describe(name="The template", target="The channel or category",
	                       inside="For a category: also every channel inside it (default: no)")
	@app_commands.autocomplete(name=_any_template)
	@require_scope(CHANGE_PERMISSIONS)
	async def template_apply(self, interaction: discord.Interaction, name: TemplateName, target: AnyChannelOption,
	                         inside: bool = False) :
		"""
		You see what would change first, and confirm it. Built in are *read-only*, *staff-only* (the roles from
		`/staff group`) and *hidden*. Channels that are synced to the category follow it, also without `inside`.

		You can only hand out permissions you have in the channel yourself.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			changes = Templates.plan(interaction.guild, name, with_inside([target], inside))
		except TemplateError as refused :
			await interaction.followup.send(str(refused), ephemeral=True)
			return
		await propose(interaction, PermissionWriter(interaction.guild, changes, TEMPLATE, interaction.user.id,
		                                            f"Applied the template {safe_name(name)}"))


async def setup(bot: Bot) :
	await bot.add_cog(PermissionCommands(bot))
