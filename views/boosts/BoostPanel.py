"""What /boost setup shows: what boosters get, with a menu to change it."""
import discord

from classes.automation.common import Refused, log_change
from classes.boosts import CustomRoles, Perks, ThankYou
from classes.kernel.StaffScopes import MANAGE_BOOSTS, has_scope
from classes.permissions.Roles import automatic_role_problem
from classes.templating import fit
from resources.configs.ConfigMapping import ConfigMapping
from views.automation.AnswerModal import AnswerModal, embed_name


def summary(guild: discord.Guild) -> str :
	perks = Perks.roles(guild)
	thanks = ThankYou.channel_id(guild.id)
	booster = guild.premium_subscriber_role
	above = CustomRoles.anchor(guild)
	if CustomRoles.anchor_id(guild.id) is None :
		own = "off, pick a role to let boosters make one with `/boostrole set`"
	else :
		own = f"on, just below {above.mention}" if above else "stopped"
	return fit("\n".join([
		"**What boosters get**",
		f"Boosting now: {len(guild.premium_subscribers)} members",
		f"Extra roles: {', '.join(role.mention for role in perks) or 'none'}",
		*(f"⚠️ {why}" for role in perks if (why := automatic_role_problem(role))),
		f"Thank-you message: {'off, pick a channel to switch it on' if thanks is None else f'in <#{thanks}>'}",
		*(["⚠️ That channel was deleted."] if thanks is not None and guild.get_channel(thanks) is None else []),
		f"A role of their own: {own}",
		*(f"⚠️ {problem}" for problem in CustomRoles.anchor_problems(guild)),
		f"-# Boosters lose these roles {Perks.GRACE.days} days after their boost ends, or when you take a role off the list. "
		f"Their own role is deleted then too.",
		f"-# Automod: pick {booster.mention if booster else 'the Server Booster role'} as an exemption in a rule to let "
		f"boosters do what it stops for others.",
	]))


class BoostPanel(discord.ui.View) :
	"""The menus and buttons of /boost setup, for the one person who opened it."""

	def __init__(self, member: discord.Member) :
		super().__init__(timeout=900)
		self.member = member
		self.perks.default_values = [discord.SelectDefaultValue.from_role(role) for role in Perks.roles(member.guild)]
		thanks = member.guild.get_channel(ThankYou.channel_id(member.guild.id) or 0)
		above = CustomRoles.anchor(member.guild)
		self.anchor.default_values = [discord.SelectDefaultValue.from_role(above)] if above else []
		self.channel.default_values = [discord.SelectDefaultValue.from_channel(thanks)] if thanks else []

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		if interaction.user.id != self.member.id :
			return False
		if has_scope(interaction.user, MANAGE_BOOSTS, interaction.channel) :
			return True
		await interaction.response.send_message("You're no longer allowed to change this.", ephemeral=True)
		return False

	async def _show(self, interaction: discord.Interaction, problem: str | None = None) -> None :
		"""Shows the panel as it is now. After a problem the menus must be drawn again: they still show the choice."""
		self.stop()
		await interaction.response.edit_message(content=summary(interaction.guild), view=BoostPanel(interaction.user),
		                                        allowed_mentions=discord.AllowedMentions.none())
		if problem :
			await interaction.followup.send(f"❌ {problem}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

	@discord.ui.select(cls=discord.ui.RoleSelect, placeholder="Extra roles for boosters", min_values=0,
	                   max_values=Perks.MAX_ROLES, row=0)
	async def perks(self, interaction: discord.Interaction, select: discord.ui.RoleSelect) :
		problem = None
		try :
			Perks.set_roles(interaction.user, list(select.values))
		except Refused as refused :
			problem = str(refused)
		await self._show(interaction, problem)

	@discord.ui.select(cls=discord.ui.ChannelSelect, placeholder="Where to thank new boosters", min_values=0, max_values=1,
	                   channel_types=[discord.ChannelType.text, discord.ChannelType.news], row=1)
	async def channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) :
		problem, guild = None, interaction.guild
		chosen = guild.get_channel(select.values[0].id) if select.values else None
		if select.values and chosen is None :
			problem = "I can't see that channel."
		elif chosen is not None and not has_scope(interaction.user, MANAGE_BOOSTS, chosen) :
			problem = f"You're not allowed to do this in {chosen.mention}."
		else :
			try :
				ThankYou.set_channel(guild, chosen)
				log_change(interaction, "boost thank-you channel", chosen.mention if chosen else None)
			except Refused as refused :
				problem = str(refused)
		await self._show(interaction, problem)

	@discord.ui.select(cls=discord.ui.RoleSelect, placeholder="Boosters' own roles go just below this role", min_values=0,
	                   max_values=1, row=2)
	async def anchor(self, interaction: discord.Interaction, select: discord.ui.RoleSelect) :
		problem, chosen = None, select.values[0] if select.values else None
		try :
			CustomRoles.set_anchor(interaction.user, chosen)
			log_change(interaction, ConfigMapping.BOOST_ROLE_ANCHOR, chosen.mention if chosen else None)
		except Refused as refused :
			problem = str(refused)
		await self._show(interaction, problem)

	@discord.ui.button(label="Change the thank-you message", style=discord.ButtonStyle.blurple, row=3)
	async def message(self, interaction: discord.Interaction, button: discord.ui.Button) :
		guild_id = interaction.guild.id
		text, embed = ThankYou.text(guild_id), embed_name(guild_id, ThankYou.embed_id(guild_id))
		if not text and not embed :
			text = ThankYou.DEFAULT_TEXT
		await interaction.response.send_modal(AnswerModal("Thank-you message", self._set_message, text, embed,
		                                                  extra=ThankYou.PLACEHOLDERS))

	async def _set_message(self, interaction: discord.Interaction, text: str, embed: str) -> None :
		ThankYou.set_message(interaction.guild, text, embed)
		log_change(interaction, "boost thank-you message", "changed")
		await self._preview(interaction)

	@discord.ui.button(label="Preview", style=discord.ButtonStyle.grey, row=3)
	async def preview(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self._preview(interaction)

	@staticmethod
	async def _preview(interaction: discord.Interaction) -> None :
		"""Shows the message privately, as if whoever asks had boosted."""
		content, embed = ThankYou.build(interaction.user)
		await interaction.response.send_message(content, **({"embed" : embed} if embed else {}), ephemeral=True,
		                                        allowed_mentions=discord.AllowedMentions.none())

	@discord.ui.button(label="Give missing roles", style=discord.ButtonStyle.grey, row=3)
	async def give(self, interaction: discord.Interaction, button: discord.ui.Button) :
		count = Perks.give_again(interaction.guild)
		await interaction.response.send_message(
			f"Giving {count} booster{'' if count == 1 else 's'} the roles they miss." if count
			else "Every booster has the roles I can give.", ephemeral=True)
