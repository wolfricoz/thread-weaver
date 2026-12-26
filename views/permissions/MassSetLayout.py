"""The panel behind /permissions set: pick channels, pick who, set permissions, then the dry run."""
import discord

from classes.automation.Triggers import BadPattern, MatchType, Trigger
from classes.permissions import MassSet
from classes.permissions.MassSet import ChannelPick, States, TYPES
from classes.permissions.Overrides import MEMBER, Override, Target
from classes.permissions.Roles import safe_name
from classes.permissions.Writer import PermissionWriter, SET
from classes.templating import fit
from resources.configs.Limits import REGEX_MAX_LIMIT
from views.permissions.ConfirmChange import propose
from views.permissions.PermissionPanel import PermissionPanel, in_words

EXAMPLES = 10


class NameModal(discord.ui.Modal, title="Channel names") :
	"""Asks for the regex that channel names must match."""

	def __init__(self, panel: "MassSetLayout") :
		super().__init__()
		self.panel = panel
		self.field = discord.ui.TextInput(required=False, max_length=REGEX_MAX_LIMIT, placeholder="^event-",
		                                  default=panel.pick.name.pattern if panel.pick.name else None)
		self.add_item(discord.ui.Label(text="Regex", component=self.field,
		                               description="Only channels with a matching name. Empty: every name."))

	async def on_submit(self, interaction: discord.Interaction) :
		await self.panel.set_name(interaction, self.field.value.strip())


class MassSetLayout(PermissionPanel) :
	"""Set permissions for roles and members on many channels at once."""

	def __init__(self, member: discord.Member) :
		super().__init__(member.id)
		self.guild = member.guild
		self.pick = ChannelPick()
		self.targets: list[Target] = []
		self.states = States()
		self.render()

	def parts(self) -> list[discord.ui.Item] :
		found = self.pick.find(self.guild)
		shown = ", ".join(channel.mention for channel in found[:EXAMPLES])
		if len(found) > EXAMPLES :
			shown += f" and {len(found) - EXAMPLES} more"
		pattern = self.pick.name.pattern.replace("`", "'") if self.pick.name else None
		channels = [f"**{len(found)}** picked{f': {shown}' if found else '.'}",
		            *([f"Name matches `{pattern}`."] if pattern else []),
		            "-# A category includes its channels. Types and names narrow the pick down, or search the whole server."]
		who = ", ".join(self._name(target) for target in self.targets) or "Nobody yet."
		picker = discord.ui.ChannelSelect(placeholder="Channels and categories", min_values=0, max_values=25,
		                                  default_values=[discord.Object(i) for i in sorted(self.pick.channel_ids)])
		types = discord.ui.Select(placeholder="Only these types", min_values=0, max_values=len(TYPES), options=[
			discord.SelectOption(label=label, value=name, default=name in self.pick.types)
			for name, (label, _) in TYPES.items()])
		everyone = Target.of(self.guild.default_role)
		roles = discord.ui.MentionableSelect(
			placeholder="Roles and members", min_values=0, max_values=25, default_values=[
				discord.Object(target.id, type=discord.User if target.kind == MEMBER else discord.Role)
				for target in self.targets if target != everyone])
		return [self.text("## Set permissions on many channels"),
		        self.text("\n".join(["### 1. Channels", *channels]), 1000),
		        self.menu(picker, self.pick_channels), self.menu(types, self.pick_types),
		        discord.ui.ActionRow(self.button("Name pattern…", self.ask_name)),
		        self.text(f"### 2. Who\n{who}", 1000), self.menu(roles, self.pick_who),
		        discord.ui.ActionRow(self.button("Remove everyone" if everyone in self.targets else "Add everyone",
		                                         self.toggle_everyone)),
		        self.text(f"### 3. Permissions\n{in_words(Override(self.states.allow, self.states.deny), self.states.neutral)}"
		                  f"\n-# Permissions you don't set here stay as they are."),
		        *self.permission_rows(), discord.ui.Separator(),
		        discord.ui.ActionRow(self.button("Preview", self.preview, discord.ButtonStyle.blurple),
		                             self.button("Clear permissions", self.clear), self.button("Close", self.close))]

	def _name(self, target: Target) -> str :
		if target.id == self.guild.id :
			return "everyone"
		return f"<@{target.id}>" if target.kind == MEMBER else f"<@&{target.id}>"

	async def pick_channels(self, interaction: discord.Interaction, values) :
		self.pick.channel_ids = {channel.id for channel in values}
		await self.refresh(interaction)

	async def pick_types(self, interaction: discord.Interaction, values) :
		self.pick.types = set(values)
		await self.refresh(interaction)

	async def ask_name(self, interaction: discord.Interaction) :
		await interaction.response.send_modal(NameModal(self))

	async def set_name(self, interaction: discord.Interaction, pattern: str) :
		try :
			self.pick.name = Trigger(MatchType.REGEX, pattern) if pattern else None
		except BadPattern as e :
			await self.tell(interaction, str(e))
			return
		await self.refresh(interaction)

	async def pick_who(self, interaction: discord.Interaction, values) :
		everyone = [target for target in self.targets if target.id == self.guild.id]
		self.targets = list(dict.fromkeys(everyone + [Target.of(value) for value in values]))
		await self.refresh(interaction)

	async def toggle_everyone(self, interaction: discord.Interaction) :
		everyone = Target.of(self.guild.default_role)
		if everyone in self.targets :
			self.targets.remove(everyone)
		else :
			self.targets.insert(0, everyone)
		await self.refresh(interaction)

	def set_state(self, state: str, permissions: int) -> str | None :
		self.states.set(state, permissions)
		return None

	async def clear(self, interaction: discord.Interaction) :
		self.states = States()
		await self.refresh(interaction)

	def missing(self) -> str | None :
		"""What still has to be picked before a preview, or why there can't be one."""
		if why := MassSet.premium_problem(self.guild.id) :
			return why
		if not self.pick.find(self.guild) :
			return "No channels are picked. Pick channels, a type or a name pattern first."
		if not self.targets :
			return "Pick who it's for first."
		if not self.states :
			return "Pick permissions and press Allow, Deny or Neutral first."
		return None

	def writer(self, run_by: int) -> PermissionWriter :
		names = ", ".join(self._plain_name(target) for target in self.targets)
		what = in_words(Override(self.states.allow, self.states.deny), self.states.neutral)
		summary = f"Set permissions for {fit(names, 200)} ({fit(what, 300)})"
		changes = MassSet.changes(self.pick.find(self.guild), self.targets, self.states)
		return PermissionWriter(self.guild, changes, SET, run_by, summary)

	def _plain_name(self, target: Target) -> str :
		"""For the log and the undo list, where a deleted role's mention says nothing."""
		if target.id == self.guild.id :
			return "everyone"
		found = self.guild.get_member(target.id) if target.kind == MEMBER else self.guild.get_role(target.id)
		return safe_name(found.name) if found else str(target.id)

	async def preview(self, interaction: discord.Interaction) :
		if missing := self.missing() :
			await self.tell(interaction, missing)
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		await propose(interaction, self.writer(interaction.user.id),
		              recheck=lambda : MassSet.premium_problem(self.guild.id))

	async def close(self, interaction: discord.Interaction) :
		self.stop()
		self.clear_items()
		self.add_item(discord.ui.Container(discord.ui.TextDisplay("Closed."), accent_colour=discord.Colour.purple()))
		await interaction.response.edit_message(view=self)
