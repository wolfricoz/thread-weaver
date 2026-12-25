"""/boost: what boosters get. In classes/boosts: the perks in Perks.py, the roles they pick from in ReadyRoles.py, their own
roles in CustomRoles.py, the thank-you message in ThankYou.py and who boosts in Tracking.py."""
from functools import partial

import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog, GroupCog
from discord_py_utilities.messages import send_response

from classes.boosts import Perks, Tracking
from classes.kernel import Scheduler
from classes.kernel.Modules import BOOSTS, ModuleCog
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import MANAGE_BOOSTS, require_scope
from views.boosts.BoostPanel import BoostPanel, summary


@app_commands.guild_only()
class BoostCommands(ModuleCog, GroupCog, name="boost", description="Choose what members get for boosting") :
	"""Choose what members get for boosting the server."""
	module = BOOSTS

	def __init__(self, bot: Bot) :
		self.bot = bot
		Scheduler.register(Perks.KIND, partial(Perks.take_back, bot))

	@app_commands.command(name="setup", description="Choose the roles and the thank-you message for boosters")
	@require_scope(MANAGE_BOOSTS)
	async def setup_(self, interaction: discord.Interaction) :
		"""
		Shows what boosters get, with a menu to change it.

		**Extra roles.** Every member who boosts gets all of these, and loses them 3 days after their boost ends, unless they
		boost again. The bot can't give roles that are above its own highest role, that have staff permissions or that have a
		staff group, and you can only pick roles below your own highest role. When you take a role off the list, boosters
		lose it. If a role couldn't be given, solve what the bot says and press *Give missing roles*.

		**Roles to pick from.** Pick up to 25 of your roles, and each booster can take one of them with `/boostrole choose`,
		swap it or drop it. The rules are the same as for extra roles: they lose it 3 days after their boost ends, or when you
		take it off the list. Use roles that are only for this: a booster who got one of them in another way loses it too. A
		role is an extra role or one to pick, not both. If a role gets staff permissions later, nobody can pick it any more,
		and boosters who have it keep it until you take it off the list or their boost ends.

		**Thank-you message.** Pick a channel and the bot thanks each new booster there, next to Discord's own message.
		Write your own text, use a saved embed (`/embed create`), or both. You can use the placeholders `{user}`,
		`{user_name}`, `{user_id}`, `{server}`, `{member_count}`, `{boosts}` (how many boosts the server has) and `{level}`
		(its boost level). It pings only the booster. Discord doesn't tell the bot about a member's second boost, so only
		the first is thanked, and a boost that stopped for less than 3 days isn't thanked again.

		**A role of their own.** Off by default, because Discord allows 250 roles on a server. Press *Allow boosters' own roles*
		and pick the role that they go under, and boosters can make their own role with `/boostrole set`. It has no permissions,
		and is deleted 3 days after their boost ends. The bot's highest role must be above the one you pick. Pick a role below
		your staff roles: Discord doesn't let staff time out or kick a member whose highest role is above theirs. Every change is
		in the moderation log, and you can delete a role by hand. When you switch this off, roles that exist stay until the boost
		ends or the booster removes them, but nobody can change them. A booster has a role from the list or their own, not both.

		**Automod.** To let boosters post what an automod rule stops for others, such as GIFs, pick your server's Server
		Booster role as an exemption in that rule.

		**Permissions:**
		- `Manage Roles`, or a staff group that can set up booster perks
		"""
		await send_response(interaction, summary(interaction.guild), view=BoostPanel(interaction.user), ephemeral=True)
		# Members who already boost get their roles now, not at the next hourly check.
		Queue().add(Tracking.compare(interaction.guild), priority=0)

	@Cog.listener("on_guild_role_delete")
	async def on_guild_role_delete(self, role: discord.Role) :
		Perks.forget_role(role)


async def setup(bot: Bot) :
	await bot.add_cog(BoostCommands(bot))
