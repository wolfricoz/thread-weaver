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
from classes.permissions import Access, Copy, MassSet, Templates, Temporary, Undo
from classes.permissions.Overrides import Target, with_inside
from classes.permissions.Roles import safe_name
from classes.permissions.Templates import BUILT_IN, NAME_LIMIT, TemplateError
from classes.permissions.Temporary import TemporaryError
from classes.permissions.Writer import COPY, PermissionWriter, TEMPLATE
from classes.support.PermissionNotice import humanize_permission
from classes.support.Transformers import AnyChannelOption
from classes.templating import fit
from views.permissions.ConfirmChange import SILENT, propose
from views.permissions.MassSetLayout import MassSetLayout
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


async def _permission(_interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the permissions a channel can have, by Discord's own names."""
	return [Choice(name=humanize_permission(name), value=name) for name in Temporary.PERMISSIONS
	        if current.lower() in humanize_permission(name).lower()][:25]


async def _grants(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: what is temporary now. Only for who may use these commands."""
	guild = interaction.guild
	if not Access.may_use(interaction) :
		return []

	def name(action) -> str :
		who = guild.get_member(action.target_id) or guild.get_role(action.target_id) or action.target_id
		if action.kind == Temporary.ROLE_KIND :
			return f"@{who}: role {guild.get_role(action.details['role']) or action.details['role']}"
		where = guild.get_channel(action.details["channel"]) or action.details["channel"]
		return f"@{who}: {humanize_permission(action.details['permission'])} in #{where}"

	named = [(action.id, name(action)[:100]) for action in Temporary.current(guild)]
	return [Choice(name=text, value=str(action_id)) for action_id, text in named if current.lower() in text.lower()][:25]


async def _temporary(interaction: discord.Interaction, work) -> None :
	"""Answers privately with what `work` returns, or with why it was refused."""
	try :
		text = await work
	except TemporaryError as refused :
		text = f"❌ {refused}"
	await interaction.followup.send(fit(text), ephemeral=True, allowed_mentions=SILENT)


def _label(channel: discord.abc.GuildChannel) -> str :
	return f"#{safe_name(channel.name)}"


@app_commands.guild_only()
class PermissionCommands(ModuleCog, GroupCog, name="permissions", description="Change channel permissions in bulk") :
	"""Copy, set and undo channel permissions, with a preview before anything changes."""
	module = SAFETY

	template = app_commands.Group(name="template", description="Named sets of permissions to use on any channel")

	temporary = app_commands.Group(name="temporary", description="Roles and permissions that end by themselves")

	def __init__(self, bot: Bot) :
		self.bot = bot
		Temporary.register(bot.get_guild)

	@app_commands.command(name="copy", description="Copy a channel's or category's permissions onto others")
	@app_commands.describe(source="Copy from this channel or category", target="Copy onto this channel or category",
	                       target_2="Another target", target_3="Another target", target_4="Another target",
	                       target_5="Another target", replace="Make the targets exactly the same (default: only add)",
	                       inside="For a target category: also every channel inside it (default: no)",
	                       only="Copy the permissions of this role or member only")
	@require_scope(CHANGE_PERMISSIONS)
	async def copy(self, interaction: discord.Interaction, source: AnyChannelOption, target: AnyChannelOption,
	               target_2: AnyChannelOption | None = None, target_3: AnyChannelOption | None = None,
	               target_4: AnyChannelOption | None = None, target_5: AnyChannelOption | None = None,
	               replace: bool = False, inside: bool = False, only: discord.Role | discord.Member | None = None) :
		"""
		You see what would change first, and confirm it. By default the source's permissions are added: what a role or
		member may do in the target is never taken away. With `replace` the target gets exactly the same permissions as the
		source. Channels that are synced to a category in the change follow it, also without `inside`.

		You can only hand out permissions you have in the channel yourself.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		if why := Access.outside(interaction.user, [source]) :
			await interaction.followup.send(why, ephemeral=True)
			return
		picked = [channel for channel in (target, target_2, target_3, target_4, target_5) if channel]
		copied = Copy.copy(source, with_inside(picked, inside), replace, Target.of(only) if only else None)
		summary = f"Copied the permissions of {_label(source)}" + (f" for {safe_name(only.name)}" if only else "")
		notes = [f"ℹ️ {copied.kept} allowed permissions stay allowed, although {source.mention} denies them. Use `replace` "
		         f"to change those too."] if copied.kept else []
		await propose(interaction, PermissionWriter(interaction.guild, copied.changes, COPY, interaction.user.id, summary),
		              notes)

	@app_commands.command(name="sync", description="Give a channel, or all channels in a category, the category's permissions")
	@app_commands.describe(target="The channel, or a category for every channel in it")
	@require_scope(CHANGE_PERMISSIONS)
	async def sync(self, interaction: discord.Interaction, target: AnyChannelOption) :
		"""
		The same as Discord's *Sync Now* button, but for a whole category at once and with undo. The channels' own
		permissions are replaced; you see what would change first, and confirm it.

		You can only hand out permissions you have in the channel yourself.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		category = target if isinstance(target, discord.CategoryChannel) else target.category
		if category is None :
			await interaction.followup.send(f"{target.mention} isn't in a category.", ephemeral=True)
			return
		changes = Copy.sync(category.channels if target is category else [target])
		await propose(interaction, PermissionWriter(interaction.guild, changes, COPY, interaction.user.id,
		                                            f"Synced channels to the category {_label(category)}"))

	@app_commands.command(name="set", description="Premium: set permissions on many channels in one go")
	@require_scope(CHANGE_PERMISSIONS)
	async def set_permissions(self, interaction: discord.Interaction) :
		"""
		Opens a panel. Pick channels by category, type, name or one by one, pick roles and members, and set permissions to
		allow, deny or neutral. *Preview* shows what would change, and you confirm it there. This is a premium feature.

		You can only hand out permissions you have in the channel yourself.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		if why := MassSet.premium_problem(interaction.guild.id) :
			await send_response(interaction, why, ephemeral=True)
			return
		await interaction.response.send_message(view=MassSetLayout(interaction.user), ephemeral=True, allowed_mentions=SILENT)

	@app_commands.command(name="undo", description="Put the last permission change back, up to 7 days later")
	@require_scope(CHANGE_PERMISSIONS)
	async def undo(self, interaction: discord.Interaction) :
		"""
		Restores the channels of the last change made with `/permissions` to how they were before it. You see what would
		change first, and confirm it. Changes made in those channels since then are undone too. Run it again to go one
		change further back.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			found = Undo.last(interaction.guild, interaction.user.id)
		except Undo.StillRunning :
			await interaction.followup.send("The last change is still being made. Try again when it's done.", ephemeral=True)
			return
		if found is None :
			await interaction.followup.send("There is no permission change from the last 7 days to undo.", ephemeral=True)
			return
		made = f"Made by <@{found.change.run_by}> {discord.utils.format_dt(found.change.created_at, 'R')}."
		await propose(interaction, found.writer, [
			made, "Anything changed in these channels since then is undone too."], done=found.finished)

	@temporary.command(name="role", description="Give a member a role for a number of hours")
	@app_commands.describe(member="Who gets it", role="The role", hours="After how many hours it comes off")
	@require_scope(CHANGE_PERMISSIONS)
	async def temporary_role(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role,
	                         hours: app_commands.Range[int, 1, Temporary.MAX_HOURS]) :
		"""
		The role comes off by itself, also if the bot was restarted. Roles with powerful permissions can't be given this way:
		use `/staffmode` for those. You can only give roles below your own highest role.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		- Manage Roles, for you and for the bot
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await _temporary(interaction, Temporary.give_role(interaction.user, member, role, hours))

	@temporary.command(name="channel", description="Allow or deny one permission in a channel for a number of hours")
	@app_commands.describe(channel="The channel or category", target="The role or member", permission="The permission",
	                       state="Allow or deny it", hours="After how many hours it goes back to how it was")
	@app_commands.choices(state=[Choice(name="Allow", value="allow"), Choice(name="Deny", value="deny")])
	@app_commands.autocomplete(permission=_permission)
	@require_scope(CHANGE_PERMISSIONS)
	async def temporary_channel(self, interaction: discord.Interaction, channel: AnyChannelOption,
	                            target: discord.Role | discord.Member, permission: str, state: Choice[str],
	                            hours: app_commands.Range[int, 1, Temporary.MAX_HOURS]) :
		"""
		You see what would change first, and confirm it. Afterwards the permission goes back to what it was, also if the bot
		was restarted. If staff change it in the meantime, their change stays. `/permissions undo` works too.

		You can only hand out permissions you have in the channel yourself.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			grant = Temporary.plan(interaction.user, channel, target, permission, state.value == "allow", hours)
		except TemporaryError as refused :
			await interaction.followup.send(f"❌ {refused}", ephemeral=True, allowed_mentions=SILENT)
			return
		await propose(interaction, grant.writer, [grant.note], recheck=grant.book, done=grant.finished)

	@temporary.command(name="list", description="Show the roles and permissions that are temporary now")
	@require_scope(CHANGE_PERMISSIONS)
	async def temporary_list(self, interaction: discord.Interaction) :
		"""
		The first to end is at the top.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		"""
		lines = [f"- {Temporary.describe(action)}, until {discord.utils.format_dt(action.run_at, 'f')}"
		         for action in Temporary.current(interaction.guild)]
		await interaction.response.send_message(fit("\n".join(lines) or "Nothing is temporary now."), ephemeral=True,
		                                        allowed_mentions=SILENT)

	@temporary.command(name="end", description="End a temporary role or permission now")
	@app_commands.describe(which="What to end")
	@app_commands.autocomplete(which=_grants)
	@require_scope(CHANGE_PERMISSIONS)
	async def temporary_end(self, interaction: discord.Interaction, which: str) :
		"""
		The role comes off, or the permission goes back to what it was before.

		Permissions:
		- Administrator, or a staff group that may change channel permissions
		- For a role: Manage Roles
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		number = int(which) if which.isascii() and which.isdecimal() and len(which) < 19 else 0
		await _temporary(interaction, Temporary.end(interaction.user, number))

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
