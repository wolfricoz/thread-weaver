"""/boostrole: a member who boosts makes a role of their own. See classes/boosts/CustomRoles.py; staff switch it on with
/boost setup (modules/Boosts.py)."""
from collections.abc import Awaitable, Callable
from functools import partial

import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog, GroupCog

from classes.automation.common import Refused
from classes.boosts import CustomRoles, Tracking
from classes.kernel import Scheduler
from classes.kernel.Modules import BOOSTS, ModuleCog
from classes.kernel.Queue import Queue
from classes.roles.RolePicks import say


@app_commands.guild_only()
class BoostRoleCommands(ModuleCog, GroupCog, name="boostrole", description="Your own role while you boost the server") :
	"""Make your own role while you boost the server."""
	module = BOOSTS

	def __init__(self, bot: Bot) :
		self.bot = bot
		Scheduler.register(CustomRoles.KIND, partial(CustomRoles.delete_due, bot))

	@app_commands.command(name="set", description="Make your own role, or change it")
	@app_commands.describe(name="What your role is called", colour="Such as #ff8800, or none",
	                       icon="A PNG or JPEG of at most 256 KB; the server needs boost level 2",
	                       remove_icon="Take the icon off your role")
	async def set_(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 100] | None = None,
	               colour: app_commands.Range[str, 1, 20] | None = None, icon: discord.Attachment | None = None,
	               remove_icon: bool = False) :
		"""
		For members who boost the server. Pick a name (up to 50 characters), a colour and an icon for a role of your own. What you leave out stays as it is. You can change it once every 10 minutes.

		- The name follows the server's word rules, and can't look like a staff role or copy another role.
		- An icon needs a server with boost level 2. The bot doesn't keep the image.
		- The role has no permissions. Discord shows the colour of your highest role that has one, so another role can go before it.
		- When your boost ends, the role is deleted after 3 days, unless you boost again.

		Server staff see in their log who made or changed a role, and switch this on with `/boost setup`.

		**Permissions:**
		- You boost the server
		- Me: Manage Roles
		"""
		member = interaction.user
		try :
			if name is None and colour is None and icon is None and not remove_icon :
				raise Refused("Fill in what you want to change: `name`, `colour` or `icon`.")
			if icon is not None and remove_icon :
				raise Refused("Pick a new icon or remove it, not both.")
			if why := CustomRoles.refusal(member) :
				raise Refused(why)
			shade = CustomRoles.parse_colour(colour) if colour is not None else None
			await interaction.response.defer(ephemeral=True)
			image = await CustomRoles.read_icon(interaction.guild, icon) if icon is not None else None
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		# Its end has to be noticed, also if the bot hasn't seen this boost yet.
		Tracking.started(member)
		self._queue(interaction, partial(CustomRoles.save, member, name, shade, image, remove_icon))

	@app_commands.command(name="remove", description="Delete your own role")
	async def remove(self, interaction: discord.Interaction) :
		"""
		Deletes the role you made with `/boostrole set`. While you boost the server, you can make a new one.

		**Permissions:**
		- Me: Manage Roles
		"""
		await interaction.response.defer(ephemeral=True)
		self._queue(interaction, partial(CustomRoles.remove, interaction.user))

	@staticmethod
	def _queue(interaction: discord.Interaction, work: Callable[[], Awaitable[str]]) -> None :
		"""One at a time, so two commands from the same member never make two roles."""
		async def run() -> None :
			try :
				answer = await work()
			except Refused as refused :
				answer = f"❌ {refused}"
			except Exception :
				await say(interaction, "❌ Something went wrong. Try again later.")
				raise
			await say(interaction, answer)

		Queue().add(run(), priority=2)

	@Cog.listener("on_guild_role_delete")
	async def on_guild_role_delete(self, role: discord.Role) :
		"""Staff deleted it by hand, or the bot did."""
		CustomRoles.forget_role(role.guild.id, role.id)


async def setup(bot: Bot) :
	await bot.add_cog(BoostRoleCommands(bot))
