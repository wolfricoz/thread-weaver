import logging
import os

import discord
from discord import app_commands
from discord.ext.commands import Cog, Bot

from classes.support.Transformers import TextChannelOption
from database.transactions.ServerTransactions import ServerTransactions
from project.data import BOT_NAME
from views.v2.HelpLayout import HelpLayout

# Published in docs/privacypolicy.md; keep the two in step.
PRIVACY_EMAIL = "rico@strykerdevelopment.com"
PRIVACY_POLICY_URL = "https://wolfricoz.github.io/thread-weaver/privacypolicy"


class General(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="archive_threads",
	                      description="Archives all threads in the specified TextChannel")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def archive_threads(self, interaction: discord.Interaction, channel: TextChannelOption) :
		"""
		Archives all threads in the specified TextChannel.

		**Permissions:**
		- Requires `Manage Guild` permission.
		"""
		await interaction.response.defer(ephemeral=True)
		count = 0
		for thread in channel.threads :
			if thread.archived :
				continue
			await thread.edit(archived=True)
			count += 1
		await interaction.followup.send(f"Archived {count} threads in {channel.mention}.")

	def support_invite(self) -> str | None :
		"""Returns the support server's invite, or None if it isn't available."""
		guild_id = os.getenv("GUILD")
		if not guild_id :
			return None
		try :
			support_server = ServerTransactions().get(int(guild_id))
		except (TypeError, ValueError) as e :
			logging.warning(f"Could not resolve the support server for the privacy command: {e}")
			return None
		if support_server is None or not support_server.invite :
			return None
		return support_server.invite

	@app_commands.command(name="help", description="Unsure of what a command does? Find it here!")
	async def help(self, interaction: discord.Interaction) :
		"""Shows how to set up the bot, and what each command does."""
		await interaction.response.send_message(view=HelpLayout(), ephemeral=True)

	@app_commands.command(name="privacy",
	                      description=f"What data {BOT_NAME} holds, and how to request its deletion")
	async def privacy(self, interaction: discord.Interaction) :
		"""
		Shows what data Community Weaver holds about you and how to have it removed.

		**Permissions:**
		- None, available to everyone.
		"""
		embed = discord.Embed(
			title=f"Your data and {BOT_NAME}",
			description=(
				f"{BOT_NAME} checks messages and posts against the rules that this server's staff set up. **The text "
				"of your messages is not stored** — it is checked and discarded. Your data is never used to train AI models, and is never sold or shared."
			),
			colour=discord.Colour.purple(),
		)
		embed.add_field(
			name="What we do store",
			value=(
				"Settings per server, the Discord ID of the server's owner, and what the features that a server uses "
				"need to work: for example warnings and other cases, tickets, who made a forum post, and who changed "
				"permissions. No message content, and no tracking of anyone between servers.\n\n"
				"`/gdpr data` sends you a copy of everything about you."
			),
			inline=False,
		)
		embed.add_field(
			name="Requesting deletion of your data",
			value=(
				"Use `/gdpr removal`. You first see what will be deleted and what stays: servers need their records "
				"of moderation and safety, such as warnings, so those stay until their own time is up.\n\n"
				f"You can also open a ticket in our support server, or email `{PRIVACY_EMAIL}`. We respond within 30 "
				"days.\n\n"
				f"If you run a server: everything {BOT_NAME} stores for it is deleted 30 days after you remove the bot."
			),
			inline=False,
		)

		view = discord.ui.View()
		view.add_item(discord.ui.Button(label="Privacy Policy", style=discord.ButtonStyle.link,
		                                url=PRIVACY_POLICY_URL))
		invite = self.support_invite()
		if invite :
			view.add_item(discord.ui.Button(label="Support Server", style=discord.ButtonStyle.link, url=invite))

		await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def setup(bot: Bot) :
	await bot.add_cog(
		General(bot),
	)
