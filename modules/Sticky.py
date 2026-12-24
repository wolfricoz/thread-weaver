"""/sticky: staff keep a message at the bottom of a channel. How that works is in classes/utility/Sticky.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import log_change, send_pages
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Modules import ModuleCog, UTILITY
from classes.kernel.StaffScopes import MANAGE_STICKY, has_scope, require_scope
from classes.logging.entries import plain
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import TextChannelOption
from classes.utility import Sticky
from database.transactions.StickyTransactions import StickyTransactions
from views.automation.AnswerModal import embed_name
from views.utility.StickyForm import StickyForm


@app_commands.guild_only()
class StickyCommands(ModuleCog, GroupCog, name="sticky", description="Messages that stay at the bottom of a channel") :
	"""Keep a message, such as the channel's rules, at the bottom of a channel."""
	module = UTILITY

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="set", description="Keep a message at the bottom of a channel, or change the one that is there")
	@app_commands.describe(channel="The text channel (default: here)")
	@require_scope(MANAGE_STICKY)
	async def set_message(self, interaction: discord.Interaction, channel: TextChannelOption | None = None) :
		"""
		Opens a form for the message: a text, one of your saved embeds (`/embed`), or both. A channel has one sticky message; using this again changes it.

		When someone posts, I delete my copy and post it again below, at most once every 15 seconds. Messages by bots don't move it. It pings nobody.

		Free servers can have 3 sticky messages. Premium has no limit, and can add link buttons.

		**Permissions:**
		- Manage Messages in the channel, or a staff group that can set up sticky messages there
		- Me: View Channel, Send Messages and Read Message History in the channel, and Embed Links for an embed
		"""
		channel = channel or interaction.channel
		if not isinstance(channel, discord.TextChannel) :
			await say(interaction, "Sticky messages only work in text channels. Pick one with `channel`.")
			return
		if not has_scope(interaction.user, MANAGE_STICKY, channel) :
			await say(interaction, f"You can't set up a sticky message in {channel.mention}.")
			return
		if missing := check_missing_channel_permissions(channel, Sticky.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=channel, purpose=Sticky.PURPOSE)
			return

		async def save(answer: discord.Interaction, text: str, embed: str, buttons: str) -> None :
			Sticky.save(channel, text, embed, buttons)
			log_change(answer, "sticky message", f"set in {channel.mention}")
			await say(answer, f"The sticky message in {channel.mention} is saved. " + (
				"I'll post it in a moment." if Sticky.is_active(channel.id) else
				f"It is paused: without premium only the {Sticky.FREE_LIMIT} oldest sticky messages work."))

		row = StickyTransactions().get(channel.id)
		await interaction.response.send_modal(StickyForm(
			save, row.text if row else "", embed_name(interaction.guild.id, row.embed_id) if row else "",
			Sticky.show_buttons(row), AccessControl().is_premium(interaction.guild.id)))

	@app_commands.command(name="remove", description="Remove a channel's sticky message")
	@app_commands.describe(channel="The text channel (default: here)")
	@require_scope(MANAGE_STICKY)
	async def remove(self, interaction: discord.Interaction, channel: TextChannelOption | None = None) :
		"""
		Removes the sticky message and deletes my copy from the channel.

		**Permissions:**
		- Manage Messages in the channel, or a staff group that can set up sticky messages there
		"""
		channel = channel or interaction.channel
		if not has_scope(interaction.user, MANAGE_STICKY, channel) :
			await say(interaction, f"You can't remove a sticky message in {channel.mention}.")
			return
		row = Sticky.remove(channel.id)
		if row is None :
			await say(interaction, f"There is no sticky message in {channel.mention}.")
			return
		Sticky.delete_copy(channel, row)
		log_change(interaction, "sticky message", f"removed from {channel.mention}")
		await say(interaction, f"The sticky message in {channel.mention} is removed.")

	@app_commands.command(name="list", description="See this server's sticky messages")
	@require_scope(MANAGE_STICKY)
	async def list_messages(self, interaction: discord.Interaction) :
		"""
		Shows which channels have a sticky message, and which of them are paused because the server no longer has premium. You only see the channels where you can change them.

		**Permissions:**
		- Manage Messages, or a staff group that can set up sticky messages
		"""
		guild, lines = interaction.guild, []
		for row in Sticky.for_guild(guild) :
			if not has_scope(interaction.user, MANAGE_STICKY, guild.get_channel(row.channel_id)) :
				continue
			name = embed_name(guild.id, row.embed_id)
			what = " and ".join(filter(None, (f"“{plain(row.text, 80)}”" if row.text else "", f"the embed `{name}`" if name else "")))
			paused = "" if Sticky.is_active(row.channel_id) else " (paused: this needs premium)"
			lines.append(f"- <#{row.channel_id}>: {what or 'empty, because its embed was deleted'}{paused}")
		await send_pages(interaction, lines or ["There are no sticky messages here. Add one with `/sticky set`."])


async def setup(bot: Bot) :
	await bot.add_cog(StickyCommands(bot))
