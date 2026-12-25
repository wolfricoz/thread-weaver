"""/starboard: staff pick where messages with enough stars are copied to. See classes/engagement/Starboard.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog

from classes.automation.common import Refused
from classes.engagement import Setup, Starboard
from classes.kernel import StaffScopes
from classes.kernel.Modules import ENGAGEMENT, ModuleCog
from classes.roles.RolePicks import say
from classes.support.Refusals import tell
from classes.support.Transformers import TextChannelOption

SCOPE = StaffScopes.MANAGE_ENGAGEMENT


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
		try :
			Setup.set_starboard(interaction.user, channel, stars, emoji)
		except Refused as refused :
			await tell(interaction, refused)
			return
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
		try :
			Setup.stop_starboard(interaction.user, interaction.channel)
		except Refused as refused :
			await say(interaction, str(refused))
			return
		await say(interaction, "The starboard is off. The copies that are there stay.")


async def setup(bot: Bot) :
	await bot.add_cog(StarboardCommands(bot))
