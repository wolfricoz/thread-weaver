"""/tag posts a text or embed that staff saved; /tags is where staff manage them (runbook item 06-6).

Two command names, because on Discord a command with subcommands can't be used on its own: with /tag create there
could be no /tag <name>.
"""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, Cog
from discord_py_utilities.messages import send_response

from classes.automation import Actions, Embeds
from classes.automation.common import Refused, clean_name, log_change, name_choices, send_pages
from classes.automation.context import member_context, member_mentions
from classes.kernel.Modules import AUTOMATION, ModuleCog
from classes.kernel.StaffScopes import MANAGE_TAGS, require_scope
from classes.templating import fit, render
from database.database import Tags as Row
from database.transactions.TagTransactions import TagTransactions
from views.automation.AnswerModal import AnswerModal, embed_name

Embeds.register_use("tags", lambda guild_id, embed_id : TagTransactions().names_with_embed(guild_id, embed_id))


async def _names(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's tags."""
	return name_choices(TagTransactions().names(interaction.guild_id), current)


class TagCommands(ModuleCog, Cog) :
	"""Saved answers: members post them with /tag, staff manage them with /tags."""
	module = AUTOMATION

	tags = app_commands.Group(name="tags", description="Make and change the answers for /tag", guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def _find(self, interaction: discord.Interaction, name: str) -> Row | None :
		"""The tag, or None after saying that there isn't one."""
		try :
			row = TagTransactions().by_name(interaction.guild.id, clean_name(name))
		except Refused :
			row = None
		if row is None :
			await send_response(interaction, "There's no tag with that name. Pick one from the list Discord suggests.",
			                    ephemeral=True)
		return row

	@app_commands.command(name="tag", description="Post one of this server's saved answers")
	@app_commands.describe(name="The tag")
	@app_commands.autocomplete(name=_names)
	@app_commands.guild_only()
	async def tag(self, interaction: discord.Interaction, name: str) :
		"""
		Posts the text or embed that staff saved under this name. Everyone can use it. It pings nobody but you, and only
		where the text says `{user}`.
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		context = member_context(interaction.user, interaction.guild)
		text = fit(render(row.text, context)).strip()
		embed = None if row.embed_id is None else Embeds.saved_embed(row.server_id, row.embed_id, context)
		if not text and embed is None :
			await send_response(interaction, "This tag is empty: its embed was deleted.", ephemeral=True)
			return
		# Not send_response(): it can't limit who is pinged.
		extra = {"embed" : embed} if embed else {}
		await interaction.response.send_message(text or None, allowed_mentions=member_mentions(interaction.user), **extra)

	@tags.command(name="create", description="Make a new tag")
	@app_commands.describe(name="What members type after /tag")
	@require_scope(MANAGE_TAGS)
	async def create(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 50]) :
		"""
		Asks for the answer: a text, a saved embed (`/embed create`) or both. The texts can have the placeholders
		`{user}` (whoever uses the tag), `{user_name}`, `{user_id}`, `{server}` and `{member_count}`.

		**Permissions:**
		- `Manage Messages`, or a staff group that can make tags
		"""
		taken = "There already is a tag called `{}`. Change it with `/tags edit`."
		try :
			name = clean_name(name)
		except Refused as refused :
			await send_response(interaction, f"❌ {refused}", ephemeral=True)
			return
		if TagTransactions().by_name(interaction.guild.id, name) is not None :
			await send_response(interaction, taken.format(name), ephemeral=True)
			return

		async def save(submitted: discord.Interaction, text: str, embed: str) -> None :
			answer = Actions.typed_reply(submitted.guild, text, embed)
			if not TagTransactions().add(submitted.guild.id, name, answer.text, answer.embed_id, submitted.user.id) :
				raise Refused(taken.format(name))
			log_change(submitted, f"tag {name}", "added")
			await submitted.response.send_message(f"Saved. Anyone can post it with `/tag {name}`.", ephemeral=True)

		await interaction.response.send_modal(AnswerModal("The answer", save))

	@tags.command(name="edit", description="Change a tag")
	@app_commands.describe(name="The tag")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_TAGS)
	async def edit(self, interaction: discord.Interaction, name: str) :
		"""
		Opens the same form as `/tags create`, with the current answer filled in.

		**Permissions:**
		- `Manage Messages`, or a staff group that can make tags
		"""
		row = await self._find(interaction, name)
		if row is None :
			return

		async def save(submitted: discord.Interaction, text: str, embed: str) -> None :
			answer = Actions.typed_reply(submitted.guild, text, embed)
			if not TagTransactions().update(row.server_id, row.name, answer.text, answer.embed_id) :
				raise Refused("This tag was deleted. Make it again with `/tags create`.")
			log_change(submitted, f"tag {row.name}", "changed")
			await submitted.response.send_message(f"Changed the tag `{row.name}`.", ephemeral=True)

		await interaction.response.send_modal(AnswerModal("The answer", save, row.text,
		                                                  embed_name(row.server_id, row.embed_id)))

	@tags.command(name="delete", description="Delete a tag")
	@app_commands.describe(name="The tag")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_TAGS)
	async def delete(self, interaction: discord.Interaction, name: str) :
		"""
		Deletes the tag for good. Messages that were already posted stay.

		**Permissions:**
		- `Manage Messages`, or a staff group that can make tags
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		TagTransactions().remove(row.server_id, row.name)
		log_change(interaction, f"tag {row.name}", None)
		await send_response(interaction, f"Deleted the tag `{row.name}`.", ephemeral=True)

	@tags.command(name="list", description="List this server's tags")
	@require_scope(MANAGE_TAGS)
	async def list_tags(self, interaction: discord.Interaction) :
		"""
		Lists every tag on this server.

		**Permissions:**
		- `Manage Messages`, or a staff group that can make tags
		"""
		names = TagTransactions().names(interaction.guild.id)
		if not names :
			await send_response(interaction, "This server has no tags. Make one with `/tags create`.", ephemeral=True)
			return
		await send_pages(interaction, [f"Tags ({len(names)}):", *(f"- `{name}`" for name in names)])


async def setup(bot: Bot) :
	await bot.add_cog(TagCommands(bot))
