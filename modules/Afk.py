"""/afk: tell the server you're away. The rest is in classes/utility/Afk.py and listeners/Afk.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot
from discord_py_utilities.messages import send_response

from classes.automod import Engine
from classes.kernel.Modules import ModuleCog, UTILITY
from classes.utility import Afk


class AfkCommands(ModuleCog) :
	"""Tell people who mention you that you're away."""
	module = UTILITY

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="afk", description="Tell people who mention you that you're away")
	@app_commands.describe(message="What they get to read, such as why or until when")
	@app_commands.guild_only()
	async def afk(self, interaction: discord.Interaction, message: app_commands.Range[str, 1, Afk.MAX_MESSAGE] = "") :
		"""
		Marks you as away in this server. Whoever mentions you gets a reply with your message, at most once every few minutes per channel. Your next message in the server ends it, and shows you up to 20 messages that mentioned you. Use it again while you're away to change your message. If you don't write anything, it ends 30 days after you set it.

		Servers can also show `[AFK]` in front of your nickname: staff switch that on with `/config toggles`, key `AFK_NICKNAME`. If the server has automod rules about words, invites or links, your message has to follow them.

		**Permissions:**
		- None, available to everyone.
		"""
		problem = await Engine.text_problem(interaction.user, message)
		if problem :
			await send_response(interaction, f"I can't show that message to others: {problem[0].lower()}{problem[1 :]} You're not "
			                                 f"AFK yet; try another message.", ephemeral=True)
			return
		Afk.set_away(interaction.user, message)
		await send_response(interaction, "You're now AFK. Your next message in this server ends it.", ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(AfkCommands(bot))
