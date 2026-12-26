"""/digest: the server's numbers of last week, for staff. See classes/analytics/Digest.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.analytics import Digest
from classes.automation.common import log_change
from classes.kernel import ServerTime, StaffScopes
from classes.kernel.Modules import ANALYTICS, ModuleCog
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import TextChannelOption
from resources.configs.ConfigMapping import ConfigMapping

SCOPE = StaffScopes.MANAGE_ANALYTICS


def _next(guild: discord.Guild) -> str :
	"""When and where the next digest comes, on one line."""
	where, due = Digest.channel_id(guild.id), Digest.next_due(guild.id)
	if where is None or due is None :
		return "No digest is planned. Pick a channel with `/digest channel`."
	return (f"The next digest comes {discord.utils.format_dt(due, 'F')} in <#{where}>: Monday 09:00 in the server's time "
	        f"zone, {ServerTime.zone_name(guild.id)} (`/config timezone`).")


@app_commands.guild_only()
class DigestCommands(ModuleCog, GroupCog, name="digest", description="The server's numbers of last week, for staff") :
	"""Get the server's numbers every week, next to the week before."""
	module = ANALYTICS

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="channel", description="Choose where the weekly digest is posted, or stop it")
	@app_commands.describe(channel="A channel only staff can see (leave empty to stop the digest)")
	@StaffScopes.require_scope(SCOPE)
	async def channel(self, interaction: discord.Interaction, channel: TextChannelOption | None = None) :
		"""
		Every Monday at 09:00, the bot posts last week's numbers next to the week before: members who joined and left, messages, and what the modules you use did (forum posts, tickets, cases, automod, boosts). The time is the server's own, set with `/config timezone`; without one it's UTC. The first digest comes next Monday. Leave `channel` empty to stop it.

		Pick a channel only staff can see: the bot warns you if everyone can. The digest has totals only and never names a member. Bots don't count, and neither do messages that automod removed. A week is seven whole days in UTC, up to the day before the digest.

		If the channel is deleted, the digest stops and the bot tells you once.

		**Permissions:**
		- Manage Server, or a staff group that can set up the weekly digest
		- Me: View Channel and Send Messages in the channel
		"""
		guild = interaction.guild
		if channel is None :
			before = Digest.channel_id(guild.id)
			Digest.set_channel(guild.id, None)
			if before is not None :
				log_change(interaction, ConfigMapping.DIGEST_CHANNEL, None)
			await say(interaction, "The weekly digest is off." if before is None else "The weekly digest has stopped.")
			return
		if not StaffScopes.has_scope(interaction.user, SCOPE, channel) :
			await say(interaction, f"You can't set up the digest in {channel.mention}.")
			return
		if missing := check_missing_channel_permissions(channel, Digest.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=channel, purpose="post the weekly digest")
			return
		Digest.set_channel(guild.id, channel)
		log_change(interaction, ConfigMapping.DIGEST_CHANNEL, channel.mention)
		warning = f"\n⚠️ Everyone can see {channel.mention}. Pick a channel only staff can see, unless you want to share " \
		          f"these numbers." if Digest.is_public(channel) else ""
		await say(interaction, f"{_next(guild)}{warning}")

	@app_commands.command(name="preview", description="See this week's numbers so far")
	@StaffScopes.require_scope(SCOPE)
	async def preview(self, interaction: discord.Interaction) :
		"""
		Shows the numbers of the week that is still going, with the totals of the whole week before, and when the next digest comes. Only you see it. It works without a digest channel too.

		**Permissions:**
		- Manage Server, or a staff group that can set up the weekly digest
		"""
		await say(interaction, f"{Digest.preview(interaction.guild.id)}\n\n{_next(interaction.guild)}")


async def setup(bot: Bot) :
	await bot.add_cog(DigestCommands(bot))
