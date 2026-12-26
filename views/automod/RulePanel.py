"""What /automod rule add and edit end with: the rule, with menus for who and where it skips, and its settings."""
import json

import discord

from classes.automation.common import Refused, log_change
from classes.automod import Rules
from classes.automod.rules import TYPES
from classes.kernel.StaffScopes import MANAGE_AUTOMOD, has_scope
from classes.logging.entries import plain
from database.database import AutomodRules
from views.automod.RuleForm import RuleForm

CHANNEL_TYPES = [discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.forum,
                 discord.ChannelType.media, discord.ChannelType.voice, discord.ChannelType.stage_voice]
MAX_SHOWN = 200


def _values(row: AutomodRules) -> dict :
	return {f.key : f.default for f in TYPES[row.rule_type].fields} | json.loads(row.settings)


def summary(row: AutomodRules, guild: discord.Guild) -> str :
	kind, values = TYPES[row.rule_type], _values(row)
	lines = [f"**{Rules.title(row)}** ({'on' if row.enabled else 'off'})", kind.help,
	         f"When someone breaks it: {Rules.action_text(row)}"]
	for field in kind.fields :
		shown = field.show(values[field.key]).replace("\n", ", ")
		lines.append(f"{field.label}: {plain(shown, MAX_SHOWN) or 'none'}")
	if kind.for_channels :
		lines.append(f"Channels it is for: {', '.join(f'<#{i}>' for i in values.get('channels', ())) or 'none yet'}")
	else :
		lines.append(f"Skips channels: {', '.join(f'<#{i}>' for i in row.channel_ids) or 'none'}")
	lines.append(f"Skips roles: {', '.join(f'<@&{i}>' for i in row.role_ids) or 'none'}")
	lines += [f"⚠️ {problem}" for problem in (Rules.permission_problem(guild, row.action), kind.warning()) if problem]
	lines.append("-# Staff are always skipped. Pick roles, such as your Server Booster role, or channels below.")
	return "\n".join(lines)


class RulePanel(discord.ui.View) :
	"""Menus and buttons for one rule, for the one person who opened it."""

	def __init__(self, member: discord.Member, row: AutomodRules) :
		super().__init__(timeout=900)
		self.member = member
		self.row = row
		guild, kind = member.guild, TYPES[row.rule_type]
		channel_ids = _values(row).get("channels", []) if kind.for_channels else row.channel_ids
		# Discord refuses a menu that starts with something that was deleted.
		self.channels.default_values = [discord.SelectDefaultValue.from_channel(channel) for i in channel_ids
		                                if (channel := guild.get_channel(i)) is not None]
		self.roles.default_values = [discord.SelectDefaultValue.from_role(role) for i in row.role_ids
		                             if (role := guild.get_role(i)) is not None]
		if kind.for_channels :
			self.channels.placeholder = "The channels this rule is for"
		if not kind.fields :
			self.remove_item(self.settings)
		self.switch.label = "Turn off" if row.enabled else "Turn on"

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		if interaction.user.id != self.member.id :
			return False
		if has_scope(interaction.user, MANAGE_AUTOMOD, interaction.channel) :
			return True
		await interaction.response.send_message("You're no longer allowed to change this.", ephemeral=True)
		return False

	async def _change(self, interaction: discord.Interaction, **changes) -> None :
		"""Saves the change and shows the result."""
		try :
			row = Rules.change(interaction.guild.id, self.row.id, **changes)
		except Refused as refused :
			await interaction.response.send_message(f"❌ {refused}", ephemeral=True)
			return
		log_change(interaction, f"automod rule {Rules.title(row)}", "changed")
		self.stop()
		await interaction.response.edit_message(content=summary(row, interaction.guild), view=RulePanel(self.member, row),
		                                        allowed_mentions=discord.AllowedMentions.none())

	@discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=CHANNEL_TYPES, placeholder="Skip these channels",
	                   min_values=0, max_values=Rules.MAX_EXEMPT, row=0)
	async def channels(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) :
		await self._change(interaction, channels=[channel.id for channel in select.values])

	@discord.ui.select(cls=discord.ui.RoleSelect, placeholder="Skip members with one of these roles", min_values=0,
	                   max_values=Rules.MAX_EXEMPT, row=1)
	async def roles(self, interaction: discord.Interaction, select: discord.ui.RoleSelect) :
		await self._change(interaction, roles=[role.id for role in select.values])

	@discord.ui.button(label="Change the settings", style=discord.ButtonStyle.blurple, row=2)
	async def settings(self, interaction: discord.Interaction, button: discord.ui.Button) :
		values = _values(self.row)
		typed = {field.key : field.show(values[field.key]) for field in TYPES[self.row.rule_type].fields}
		await interaction.response.send_modal(RuleForm(self.row.rule_type, self._set, typed))

	async def _set(self, interaction: discord.Interaction, typed: dict[str, str]) -> None :
		settings = Rules.read_settings(self.row.rule_type, typed)
		Rules.check_settings(interaction.guild.id, self.row.rule_type, settings, self.row.id)  # refused: back to the form
		await self._change(interaction, settings=settings)

	@discord.ui.button(label="Turn off", style=discord.ButtonStyle.grey, row=2)
	async def switch(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self._change(interaction, enabled=not self.row.enabled)
