"""/embed: staff make embeds with a form and a live preview, save them by name and post them (runbook item 06-4).

Other features use the saved embeds too, so this isn't part of a module that can be switched off. The checks and the
storage are in classes/automation/Embeds.py, the form in views/automation/EmbedBuilder.py.
"""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation import Embeds
from classes.automation.common import Refused, clean_name, log_change, name_choices, send_pages
from classes.automation.context import member_context, member_mentions
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import MANAGE_EMBEDS, has_scope, require_scope
from classes.support.PermissionNotice import humanize_permission
from classes.support.Transformers import PostChannelOption
from database.database import SavedEmbeds
from database.transactions.EmbedTransactions import EmbedTransactions
from views.automation.EmbedBuilder import EmbedBuilder
from views.buttons.ConfirmButtons import ConfirmButtons


async def _names(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's saved embeds."""
	return name_choices(EmbedTransactions().names(interaction.guild_id), current)


def _send_permission(channel) -> str :
	return "send_messages_in_threads" if isinstance(channel, discord.Thread) else "send_messages"


@app_commands.guild_only()
class SavedEmbedCommands(GroupCog, name="embed", description="Make embeds, save them by name and post them") :
	"""Make embeds with a form and live preview, save them by name, and post or reuse them."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def _find(self, interaction: discord.Interaction, name: str) -> SavedEmbeds | None :
		"""The embed, or None after saying that there isn't one."""
		row = Embeds.by_name(interaction.guild.id, name)
		if row is None :
			await send_response(interaction, "There's no saved embed with that name. See `/embed list`.", ephemeral=True)
		return row

	@app_commands.command(name="create", description="Make a new embed with a form and a live preview")
	@app_commands.describe(name="What to call it, so you can find it again")
	@require_scope(MANAGE_EMBEDS)
	async def create(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 50]) :
		"""
		Opens a private preview with buttons for the texts, the images and up to 25 fields. The preview changes with
		everything you fill in. Nobody else sees it until you save it and post it.

		You can use placeholders in the texts: `{user}`, `{user_name}`, `{user_id}`, `{server}` and `{member_count}`.
		Images are links that start with https://.

		**Permissions:**
		- `Manage Server`, or a staff group that can make embeds
		"""
		guild, user = interaction.guild, interaction.user
		try :
			name = clean_name(name)
		except Refused as refused :
			await send_response(interaction, str(refused), ephemeral=True)
			return
		if Embeds.by_name(guild.id, name) is not None :
			await send_response(interaction, f"There already is an embed called `{name}`. Change it with `/embed edit`.",
			                    ephemeral=True)
			return

		def save(data: dict) -> None :
			Embeds.create(guild.id, name, data, user.id)
			log_change(interaction, f"embed {name}", "added")

		await EmbedBuilder(user, name, save).start(interaction)

	@app_commands.command(name="edit", description="Change a saved embed")
	@app_commands.describe(name="The saved embed")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_EMBEDS)
	async def edit(self, interaction: discord.Interaction, name: str) :
		"""
		Opens the same form as `/embed create`. Messages that were already posted don't change; everything the bot posts
		with this embed from now on does.

		**Permissions:**
		- `Manage Server`, or a staff group that can make embeds
		"""
		row = await self._find(interaction, name)
		if row is None :
			return

		def save(data: dict) -> None :
			Embeds.change(row.server_id, row.id, data)
			log_change(interaction, f"embed {row.name}", "changed")

		await EmbedBuilder(interaction.user, row.name, save, row.data).start(interaction)

	@app_commands.command(name="preview", description="Look at a saved embed; only you see it")
	@app_commands.describe(name="The saved embed")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_EMBEDS)
	async def preview(self, interaction: discord.Interaction, name: str) :
		"""
		Shows the embed to you alone, with the placeholders filled in with your own name.

		**Permissions:**
		- `Manage Server`, or a staff group that can make embeds
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		embed = Embeds.build(row.data, member_context(interaction.user, interaction.guild))
		await interaction.response.send_message(embed=embed, ephemeral=True)

	@app_commands.command(name="post", description="Post a saved embed in a channel")
	@app_commands.describe(name="The saved embed", channel="Where to post it (default: here)")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_EMBEDS)
	async def post(self, interaction: discord.Interaction, name: str, channel: PostChannelOption | None = None) :
		"""
		Posts the embed as a message from the bot. `{user}` becomes you. You need to be able to write in the channel
		yourself.

		**Permissions:**
		- `Manage Server`, or a staff group that can make embeds
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		channel = channel or interaction.channel
		send = _send_permission(channel)
		own = channel.permissions_for(interaction.user)
		if not (own.view_channel and getattr(own, send)) or not has_scope(interaction.user, MANAGE_EMBEDS, channel) :
			await send_response(interaction, f"You can't post embeds in {channel.mention}.", ephemeral=True)
			return
		if missing := check_missing_channel_permissions(channel, ["view_channel", send, "embed_links"]) :
			await send_response(interaction, f"❌ I need {' and '.join(f'**{humanize_permission(p)}**' for p in missing)} "
			                                 f"in {channel.mention} to post it.", ephemeral=True)
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		embed = Embeds.build(row.data, member_context(interaction.user, interaction.guild))
		Queue().add(self._post(interaction, channel, embed), priority=2)

	@staticmethod
	async def _post(interaction: discord.Interaction, channel, embed: discord.Embed) -> None :
		try :
			message = await channel.send(embed=embed, allowed_mentions=member_mentions(interaction.user))
		except discord.HTTPException as e :
			await interaction.followup.send(f"❌ Discord didn't accept it: {e.text or 'unknown reason'}"[:1900], ephemeral=True)
			return
		await interaction.followup.send(f"Posted: {message.jump_url}", ephemeral=True)

	@app_commands.command(name="delete", description="Delete a saved embed")
	@app_commands.describe(name="The saved embed")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_EMBEDS)
	async def delete(self, interaction: discord.Interaction, name: str) :
		"""
		Deletes the embed for good, after asking you to confirm. Messages that were already posted stay. An embed that a tag
		or autoresponder uses can't be deleted until that is changed.

		**Permissions:**
		- `Manage Server`, or a staff group that can make embeds
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		if uses := Embeds.used_by(row.server_id, row.id) :
			await send_response(interaction, str(Embeds.InUse(uses)), ephemeral=True)
			return
		if not await ConfirmButtons("Deleting it...").send_confirmation(
				interaction, f"Delete the embed `{row.name}` for good?") :
			return
		try :
			Embeds.delete(row.server_id, row.id)
		except Refused as refused :
			await interaction.followup.send(str(refused), ephemeral=True)
			return
		log_change(interaction, f"embed {row.name}", None)
		await interaction.followup.send(f"Deleted the embed `{row.name}`.", ephemeral=True)

	@app_commands.command(name="list", description="List the saved embeds and where they are used")
	@require_scope(MANAGE_EMBEDS)
	async def list_embeds(self, interaction: discord.Interaction) :
		"""
		Lists the server's saved embeds, with what uses each one.

		**Permissions:**
		- `Manage Server`, or a staff group that can make embeds
		"""
		lines = []
		for row in EmbedTransactions().for_server(interaction.guild.id) :
			uses = Embeds.used_by(row.server_id, row.id)
			lines.append(f"- `{row.name}`, changed {discord.utils.format_dt(row.updated_at, 'R')}"
			             + (f"; used by {'; '.join(uses)}" if uses else ""))
		if not lines :
			await send_response(interaction, "This server has no saved embeds. Make one with `/embed create`.", ephemeral=True)
			return
		await send_pages(interaction, ["Saved embeds:", *lines])


async def setup(bot: Bot) :
	await bot.add_cog(SavedEmbedCommands(bot))
