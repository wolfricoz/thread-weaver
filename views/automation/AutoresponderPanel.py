"""What /autoresponder add and edit end with: a summary, with menus for its channels and roles."""
import discord

from classes.automation import Actions, Autoresponders
from classes.automation.Triggers import MatchType
from classes.automation.common import Refused, log_change
from classes.logging.entries import one_line
from classes.templating import fit
from database.database import Autoresponders as Row
from views.automation.AnswerModal import AnswerModal, embed_name

MATCH_LABELS = {
	MatchType.CONTAINS    : "contains",
	MatchType.EXACT       : "is exactly",
	MatchType.STARTS_WITH : "starts with",
	MatchType.REGEX       : "matches the regex",
}
CHANNEL_TYPES = [discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.forum,
                 discord.ChannelType.media, discord.ChannelType.voice, discord.ChannelType.stage_voice]


def looks_for(row: Row) -> str :
	"""Such as: contains `hello`."""
	return f"{MATCH_LABELS.get(row.match_type, row.match_type)} `{row.pattern.replace('`', 'ˋ')}`"


def summary(row: Row) -> str :
	embed = embed_name(row.server_id, row.embed_id)
	return "\n".join([
		f"**Autoresponder `{row.name}`** ({'on' if row.enabled else 'off'})",
		f"Answers when a message {looks_for(row)}",
		f"Channels: {', '.join(f'<#{i}>' for i in row.channel_ids) or 'all'}",
		f"Members: {', '.join(f'<@&{i}>' for i in row.role_ids) or 'everyone'}",
		f"At most once every {row.cooldown} seconds",
		f"Text: {discord.utils.escape_markdown(fit(one_line(row.reply), 120)) if row.reply else 'none'}",
		f"Embed: {f'`{embed}`' if embed else 'none'}",
		"-# Pick channels or roles below to limit it to those. Pick none to let it work everywhere, for everyone.",
	])


class AutoresponderPanel(discord.ui.View) :
	"""Menus and buttons for one autoresponder, for the one person who opened it."""

	def __init__(self, member: discord.Member, row: Row) :
		super().__init__(timeout=900)
		self.member = member
		self.row = row
		guild = member.guild
		# Discord refuses a menu that starts with something that was deleted.
		self.channels.default_values = [discord.SelectDefaultValue.from_channel(channel) for i in row.channel_ids
		                                if (channel := guild.get_channel(i)) is not None]
		self.roles.default_values = [discord.SelectDefaultValue.from_role(role) for i in row.role_ids
		                             if (role := guild.get_role(i)) is not None]
		self.switch.label = "Turn off" if row.enabled else "Turn on"

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		if interaction.user.id != self.member.id :
			return False
		if Autoresponders.may_manage(interaction.user, self.row.channel_ids) :
			return True
		await interaction.response.send_message("You're no longer allowed to change this.", ephemeral=True)
		return False

	async def _change(self, interaction: discord.Interaction, **changes) -> None :
		"""Saves the change and shows the result."""
		try :
			row = Autoresponders.change(interaction.guild, self.row.name, **changes)
		except Refused as refused :
			await interaction.response.send_message(str(refused), ephemeral=True)
			return
		log_change(interaction, f"autoresponder {row.name}", "changed")
		self.stop()
		await interaction.response.edit_message(content=summary(row), view=AutoresponderPanel(self.member, row),
		                                        allowed_mentions=discord.AllowedMentions.none())

	@discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=CHANNEL_TYPES, placeholder="Only in these channels",
	                   min_values=0, max_values=Autoresponders.MAX_LIMITS, row=0)
	async def channels(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) :
		chosen = [channel.id for channel in select.values]
		if not Autoresponders.may_manage(interaction.user, chosen) :
			await interaction.response.send_message("Your staff group doesn't work in all of those channels.", ephemeral=True)
			return
		await self._change(interaction, channels=chosen)

	@discord.ui.select(cls=discord.ui.RoleSelect, placeholder="Only for members with one of these roles", min_values=0,
	                   max_values=Autoresponders.MAX_LIMITS, row=1)
	async def roles(self, interaction: discord.Interaction, select: discord.ui.RoleSelect) :
		await self._change(interaction, roles=[role.id for role in select.values])

	@discord.ui.button(label="Change the answer", style=discord.ButtonStyle.blurple, row=2)
	async def answer(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.send_modal(AnswerModal("The answer", self._set_answer, self.row.reply,
		                                                  embed_name(self.row.server_id, self.row.embed_id)))

	async def _set_answer(self, interaction: discord.Interaction, text: str, embed: str) -> None :
		await self._change(interaction, reply=Actions.typed_reply(interaction.guild, text, embed))

	@discord.ui.button(label="Turn off", style=discord.ButtonStyle.grey, row=2)
	async def switch(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self._change(interaction, enabled=not self.row.enabled)
