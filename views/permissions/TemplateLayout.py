"""The editor for a server's own permission template: /permissions template create and edit."""
import discord

from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import permission_template
from classes.permissions import Templates
from classes.permissions.Overrides import Override
from classes.permissions.Roles import safe_name
from classes.permissions.Templates import EVERYONE, Entries, Entry, ONE_ROLE, STAFF, TemplateError
from views.permissions.PermissionPanel import ALLOW, DENY, NEUTRAL, PermissionPanel, in_words

GROUPS = {EVERYONE : "Everyone", STAFF : "The staff roles (/staff group)"}


def describe(guild: discord.Guild, entries: Entries) -> list[str] :
	"""One line per role in a template."""
	lines = []
	for entry, override in entries.items() :
		role = guild.get_role(entry.role_id) if entry.kind == ONE_ROLE else None
		name = GROUPS.get(entry.kind) or (safe_name(role.name) if role else f"deleted role ({entry.role_id})")
		lines.append(f"- **{name}**: {in_words(override)}")
	return lines


class TemplateLayout(PermissionPanel) :
	"""Pick who, pick permissions, press Allow, Deny or Neutral, repeat, and save."""

	def __init__(self, member: discord.Member, name: str, entries: Entries, template_id: int | None = None,
	             note: str | None = None) :
		"""template_id: the template that's edited, or None for a new one."""
		super().__init__(member.id)
		self.guild = member.guild
		self.name = name
		self.entries = dict(entries)
		self.template_id = template_id
		self.note = note
		self.groups: set[str] = set()
		self.role_ids: list[int] = []
		self.render()

	def parts(self) -> list[discord.ui.Item] :
		lines = [f"## Template: {safe_name(self.name)}"]
		lines += describe(self.guild, self.entries) or ["Empty. Pick who it's for, then their permissions."]
		if self.note :
			lines.append(f"-# {self.note}")
		groups = discord.ui.Select(placeholder="Who: everyone or the staff roles", min_values=0, max_values=len(GROUPS),
		                           options=[discord.SelectOption(label=label, value=kind, default=kind in self.groups)
		                                    for kind, label in GROUPS.items()])
		roles = discord.ui.RoleSelect(placeholder="Who: roles", min_values=0, max_values=25, default_values=[
			discord.Object(role_id, type=discord.Role) for role_id in self.role_ids])
		return [self.text("\n".join(lines), 3000), self.text("### 1. Who"),
		        self.menu(groups, self.pick_groups), self.menu(roles, self.pick_roles),
		        self.text("### 2. Permissions\nNeutral takes a permission out of the template: the channel's own setting stays."),
		        *self.permission_rows(), discord.ui.Separator(),
		        discord.ui.ActionRow(self.button("Save", self.save, discord.ButtonStyle.blurple),
		                             self.button("Cancel", self.cancel))]

	async def pick_groups(self, interaction: discord.Interaction, values) :
		self.groups = set(values)
		await interaction.response.defer()

	async def pick_roles(self, interaction: discord.Interaction, values) :
		self.role_ids = [role.id for role in values]
		await interaction.response.defer()

	def set_state(self, state: str, permissions: int) -> str | None :
		chosen = {Entry(kind) for kind in self.groups}
		chosen |= {Entry(EVERYONE) if i == self.guild.id else Entry(ONE_ROLE, i) for i in self.role_ids}
		if not chosen :
			return "Pick who gets these permissions first: everyone, the staff roles, or one or more roles."
		if len(chosen | self.entries.keys()) > Templates.MAX_ENTRIES :
			return f"A template can have {Templates.MAX_ENTRIES} roles."
		for entry in chosen :
			override = self.entries.get(entry, Override()).merge(
				allow=permissions if state == ALLOW else 0, deny=permissions if state == DENY else 0,
				neutral=permissions if state == NEUTRAL else 0)
			if override :
				self.entries[entry] = override
			else :
				self.entries.pop(entry, None)
		return None

	async def save(self, interaction: discord.Interaction) :
		try :
			Templates.save(interaction.user, self.name, self.entries, self.template_id)
		except TemplateError as refused :
			await self.tell(interaction, str(refused))
			return
		self.stop()
		LogRouter.post(self.guild, LogCategory.MODERATION, permission_template(
			interaction.user.id, "created" if self.template_id is None else "changed", self.name))
		await self._close(interaction, f"Saved the template **{safe_name(self.name)}**. Use it with "
		                               f"`/permissions template apply`. Channels it was applied to before don't change.")

	async def cancel(self, interaction: discord.Interaction) :
		self.stop()
		await self._close(interaction, "Cancelled. Nothing was saved.")

	async def _close(self, interaction: discord.Interaction, text: str) -> None :
		self.clear_items()
		self.add_item(discord.ui.Container(discord.ui.TextDisplay(text), accent_colour=discord.Colour.purple()))
		await interaction.response.edit_message(view=self)
