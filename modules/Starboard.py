"""/starboard: staff pick where messages with enough stars are copied to. See classes/engagement/Starboard.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import log_change
from classes.engagement import Starboard
from classes.kernel import StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import ENGAGEMENT, ModuleCog
from classes.roles.RolePanels import PanelError, clean_emoji
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import TextChannelOption
from resources.configs.ConfigMapping import ConfigMapping

SCOPE = StaffScopes.MANAGE_ENGAGEMENT
KEYS = (ConfigMapping.STARBOARD_CHANNEL, ConfigMapping.STARBOARD_THRESHOLD, ConfigMapping.STARBOARD_EMOJI)


@app_commands.guild_only()
class StarboardCommands(ModuleCog, GroupCog, name="starboard", description="A channel with the messages members starred") :
	"""Copy the messages that members star the most to one channel."""
	module = ENGAGEMENT

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="setup", description="Pick the starboard channel, and when a message gets there")
	@app_commands.describe(channel="Where starred messages are copied to",
	                       stars="How many stars a message needs (default: 3)", emoji="The reaction that counts (default: ⭐)")
	@StaffScopes.require_scope(SCOPE)
	async def setup_channel(self, interaction: discord.Interaction, channel: TextChannelOption,
	                        stars: app_commands.Range[int, 1, Starboard.MAX_STARS] | None = None, emoji: str | None = None) :
		"""
		Messages with enough ⭐ reactions are copied to this channel: the author, the text, the first picture and a link. The count is kept up to date, and the copy goes when the message has too few stars again or is deleted. A starred forum post is shown as a whole: its title, tags, first message and number of replies.

		- The author's own star doesn't count.
		- Messages from age-restricted channels only go to an age-restricted starboard.
		- Messages from channels that not everyone on the starboard can see are never copied, and neither are private threads.

		Use the command again to change something; what you leave out stays the same. Copies that are already there stay in their channel.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		- Me: View Channel, Send Messages, Embed Links and Read Message History in the starboard, and View Channel and Read
		  Message History where members write
		"""
		if not StaffScopes.has_scope(interaction.user, SCOPE, channel) :
			await say(interaction, f"You can't set up a starboard in {channel.mention}.")
			return
		if missing := check_missing_channel_permissions(channel, Starboard.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=channel, purpose="fill the starboard")
			return
		changes = {ConfigMapping.STARBOARD_CHANNEL : str(channel.id)}
		if stars :
			changes[ConfigMapping.STARBOARD_THRESHOLD] = str(stars)
		if emoji :
			try :
				changes[ConfigMapping.STARBOARD_EMOJI] = clean_emoji(interaction.guild, emoji)
			except PanelError as refused :
				await say(interaction, str(refused))
				return
		for key, value in changes.items() :
			ConfigData().add_key(interaction.guild.id, key, value, overwrite=True)
			log_change(interaction, key, channel.mention if key == ConfigMapping.STARBOARD_CHANNEL else value)
		now = Starboard.settings(interaction.guild.id)
		await say(interaction, f"Messages with {now.stars} {now.emoji} or more are copied to {channel.mention}.")

	@app_commands.command(name="stop", description="Stop copying starred messages")
	@StaffScopes.require_scope(SCOPE)
	async def stop(self, interaction: discord.Interaction) :
		"""
		Nothing new is copied, and the number of stars is no longer updated. The copies stay, but one still goes when its message is deleted.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		"""
		now = Starboard.settings(interaction.guild.id)
		if now is None :
			await say(interaction, "There is no starboard.")
			return
		board = interaction.guild.get_channel(now.channel_id) or interaction.channel
		if not StaffScopes.has_scope(interaction.user, SCOPE, board) :
			await say(interaction, f"You can't change the starboard in {board.mention}.")
			return
		for key in KEYS :
			ConfigData().remove_key(interaction.guild.id, key)
		log_change(interaction, ConfigMapping.STARBOARD_CHANNEL, None)
		await say(interaction, "The starboard is off. The copies that are there stay.")


async def setup(bot: Bot) :
	await bot.add_cog(StarboardCommands(bot))
