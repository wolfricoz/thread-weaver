import discord
from discord import Message
from discord_py_utilities.messages import send_message

from classes.automation.common import Refused
from classes.discordcontrollers.forum import ForumSettings
from database.transactions.ForumTransactions import ForumTransactions


class ForumPatternController :

	def __init__(self, guild_id: int) :
		self.forums = [forum.id for forum in ForumTransactions().get_all(guild_id)]
		pass

	def check_forum_in_config(self, channel_id: int) :
		if channel_id not in self.forums :
			return False
		return True

	async def add_pattern(self, interaction: discord.Interaction, channel: discord.TextChannel | discord.ForumChannel,
	                      name: str, pattern: str, action: str = "BLOCK") -> Message | None :
		try :
			ForumSettings.save_pattern(interaction.guild.id, channel, name, pattern, action)
		except Refused as refused :
			return await send_message(interaction.channel, str(refused))
		return None

	async def remove_pattern(self, interaction: discord.Interaction, channel: discord.TextChannel | discord.ForumChannel,
	                         name: str) -> Message | None :
		if not self.check_forum_in_config(channel.id) :
			return await send_message(interaction.channel,
			                          f"{channel.name} is not registered as a forum channel. Please add it first using `/forum add`.")

		pattern = ForumTransactions().get_pattern(channel.id, name.lower())
		if pattern is None :
			return await send_message(interaction.channel, f"No pattern with the name `{name}` found for {channel.name}.")
		ForumTransactions().remove_pattern(pattern.id)
		return None
