"""What /boost setup shows: what boosters get, with a menu to change it."""
import discord

from classes.automation.common import Refused
from classes.boosts import Perks
from classes.kernel.StaffScopes import MANAGE_BOOSTS, has_scope
from classes.permissions.Roles import automatic_role_problem
from classes.templating import fit


def summary(guild: discord.Guild) -> str :
	perks = Perks.roles(guild)
	booster = guild.premium_subscriber_role
	return fit("\n".join([
		"**What boosters get**",
		f"Boosting now: {len(guild.premium_subscribers)} members",
		f"Extra roles: {', '.join(role.mention for role in perks) or 'none'}",
		*(f"⚠️ {why}" for role in perks if (why := automatic_role_problem(role))),
		f"-# Boosters lose these roles {Perks.GRACE.days} days after their boost ends, or when you take a role off the list.",
		f"-# Automod: pick {booster.mention if booster else 'the Server Booster role'} as an exemption in a rule to let "
		f"boosters do what it stops for others.",
	]))


class BoostPanel(discord.ui.View) :
	"""The menus and buttons of /boost setup, for the one person who opened it."""

	def __init__(self, member: discord.Member) :
		super().__init__(timeout=900)
		self.member = member
		self.perks.default_values = [discord.SelectDefaultValue.from_role(role) for role in Perks.roles(member.guild)]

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

	@discord.ui.button(label="Give missing roles", style=discord.ButtonStyle.grey, row=2)
	async def give(self, interaction: discord.Interaction, button: discord.ui.Button) :
		count = Perks.give_again(interaction.guild)
		await interaction.response.send_message(
			f"Giving {count} booster{'' if count == 1 else 's'} the roles they miss." if count
			else "Every booster has the roles I can give.", ephemeral=True)
