"""/autoresponder: staff choose which messages the bot answers by itself, and with what (runbook item 06-5).

The rules and the answering are in classes/automation/Autoresponders.py.
"""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_response

from classes.automation import Actions, Autoresponders
from classes.automation.Autoresponders import DEFAULT_COOLDOWN, FREE_LIMIT, MAX_COOLDOWN, MIN_COOLDOWN
from classes.automation.Triggers import MatchType
from classes.automation.common import Refused, clean_name, log_change, name_choices, send_pages
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Modules import AUTOMATION, ModuleCog
from classes.kernel.StaffScopes import MANAGE_AUTORESPONDERS, require_scope
from classes.support.Transformers import WatchChannelOption
from database.database import Autoresponders as Row
from database.transactions.AutoresponderTransactions import AutoresponderTransactions
from views.automation.AnswerModal import AnswerModal
from views.automation.AutoresponderPanel import AutoresponderPanel, looks_for, summary

MATCHES = [Choice(name="contains", value=MatchType.CONTAINS.value), Choice(name="exact", value=MatchType.EXACT.value),
           Choice(name="starts with", value=MatchType.STARTS_WITH.value), Choice(name="regex", value=MatchType.REGEX.value)]
Cooldown = app_commands.Range[int, MIN_COOLDOWN, MAX_COOLDOWN]
ONLY_THERE = "Your staff group only works in some channels, so you can only manage autoresponders limited to those."


async def _names(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's autoresponders."""
	return name_choices([row.name for row in AutoresponderTransactions().for_server(interaction.guild_id)], current)


@app_commands.guild_only()
class AutoresponderCommands(ModuleCog, GroupCog, name="autoresponder", description="Let the bot answer messages") :
	"""Choose which messages the bot answers by itself, and with what."""
	module = AUTOMATION

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def _find(self, interaction: discord.Interaction, name: str) -> Row | None :
		"""The autoresponder, or None after saying why this member can't change it."""
		try :
			row = AutoresponderTransactions().by_name(interaction.guild.id, clean_name(name))
		except Refused :
			row = None
		if row is None :
			await send_response(interaction, "There's no autoresponder with that name. See `/autoresponder list`.",
			                    ephemeral=True)
			return None
		if not Autoresponders.may_manage(interaction.user, row.channel_ids) :
			await send_response(interaction, ONLY_THERE, ephemeral=True)
			return None
		return row

	@app_commands.command(name="add", description="Answer messages that match a text or regex")
	@app_commands.describe(name="What to call it", match="How to compare a message with the pattern",
	                       pattern="The text or regex to look for; upper and lower case are the same",
	                       cooldown=f"Seconds between two answers (default: {DEFAULT_COOLDOWN})",
	                       channel="Only answer in this channel (you can pick more afterwards)",
	                       role="Only answer members with this role (you can pick more afterwards)")
	@app_commands.choices(match=MATCHES)
	@require_scope(MANAGE_AUTORESPONDERS)
	async def add(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 50], match: Choice[str],
	              pattern: str, cooldown: Cooldown = DEFAULT_COOLDOWN, channel: WatchChannelOption | None = None,
	              role: discord.Role | None = None) :
		"""
		Asks for the answer: a text, a saved embed (`/embed create`) or both. The texts can have the placeholders
		`{user}`, `{user_name}`, `{user_id}`, `{server}` and `{member_count}`. Afterwards you can pick channels and roles.

		`contains` also finds the text inside a longer word; for whole words, use a regex such as `\\bword\\b`. A message
		gets one answer: from the oldest autoresponder that matches and isn't waiting for its cooldown. Bots get no
		answer, and the answer pings nobody but the author. Messages that the forum automod removes are not answered.

		Free servers can have 25 autoresponders; premium servers have no limit.

		**Permissions:**
		- `Manage Server`, or a staff group that can manage autoresponders
		"""
		channels, roles = [channel.id] if channel else [], [role.id] if role else []
		if not Autoresponders.may_manage(interaction.user, channels) :
			await send_response(interaction, f"{ONLY_THERE} Pick a `channel`.", ephemeral=True)
			return
		try :  # before the form, so nobody writes an answer for nothing
			Autoresponders.check_new(interaction.guild.id, name, match.value, pattern)
		except Refused as refused :
			await send_response(interaction, f"❌ {refused}", ephemeral=True)
			return

		async def save(submitted: discord.Interaction, text: str, embed: str) -> None :
			row = Autoresponders.add(submitted.guild, name, match.value, pattern,
			                         Actions.typed_reply(submitted.guild, text, embed), channels=channels, roles=roles,
			                         cooldown=cooldown)
			log_change(submitted, f"autoresponder {row.name}", "added")
			await self._show(submitted, row)

		await interaction.response.send_modal(AnswerModal("The answer", save))

	@staticmethod
	async def _show(interaction: discord.Interaction, row: Row) -> None :
		await interaction.response.send_message(summary(row), view=AutoresponderPanel(interaction.user, row),
		                                        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

	@app_commands.command(name="edit", description="Change an autoresponder: its answer, channels, roles and more")
	@app_commands.describe(name="The autoresponder", match="How to compare a message with the pattern",
	                       pattern="The text or regex to look for", cooldown="Seconds between two answers")
	@app_commands.choices(match=MATCHES)
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_AUTORESPONDERS)
	async def edit(self, interaction: discord.Interaction, name: str, match: Choice[str] | None = None,
	               pattern: str | None = None, cooldown: Cooldown | None = None) :
		"""
		Changes what you fill in, then shows the autoresponder with menus for its channels and roles, and buttons to change
		the answer or turn it off or on.

		**Permissions:**
		- `Manage Server`, or a staff group that can manage autoresponders
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		if match is not None or pattern is not None or cooldown is not None :
			try :
				row = Autoresponders.change(interaction.guild, row.name, match_type=match.value if match else None,
				                            pattern=pattern, cooldown=cooldown)
			except Refused as refused :
				await send_response(interaction, f"❌ {refused}", ephemeral=True)
				return
			log_change(interaction, f"autoresponder {row.name}", "changed")
		await self._show(interaction, row)

	@app_commands.command(name="remove", description="Remove an autoresponder")
	@app_commands.describe(name="The autoresponder")
	@app_commands.autocomplete(name=_names)
	@require_scope(MANAGE_AUTORESPONDERS)
	async def remove(self, interaction: discord.Interaction, name: str) :
		"""
		Removes it for good. To stop it for a while, use `/autoresponder edit` and turn it off.

		**Permissions:**
		- `Manage Server`, or a staff group that can manage autoresponders
		"""
		row = await self._find(interaction, name)
		if row is None :
			return
		Autoresponders.remove(interaction.guild.id, row.name)
		log_change(interaction, f"autoresponder {row.name}", None)
		await send_response(interaction, f"Removed the autoresponder `{row.name}`.", ephemeral=True)

	@app_commands.command(name="list", description="List the autoresponders")
	@require_scope(MANAGE_AUTORESPONDERS)
	async def list_all(self, interaction: discord.Interaction) :
		"""
		Lists the autoresponders in the order they are tried, with what each one looks for.

		**Permissions:**
		- `Manage Server`, or a staff group that can manage autoresponders
		"""
		rows = AutoresponderTransactions().for_server(interaction.guild.id)
		if not rows :
			await send_response(interaction, "This server has no autoresponders. Add one with `/autoresponder add`.",
			                    ephemeral=True)
			return
		premium = AccessControl().is_premium(interaction.guild.id)
		lines = [f"Autoresponders ({len(rows)}{'' if premium else f' of {FREE_LIMIT}'}):"]
		for place, row in enumerate(rows) :
			state = "" if row.enabled else " (off)"
			if place >= FREE_LIMIT and not premium :
				state = " (waiting: over the free limit)"
			limits = [text for text, ids in (("some channels", row.channel_ids), ("some roles", row.role_ids)) if ids]
			lines.append(f"- `{row.name}`{state}: {looks_for(row)}" + (f", only {' and '.join(limits)}" if limits else ""))
		await send_pages(interaction, lines)


async def setup(bot: Bot) :
	await bot.add_cog(AutoresponderCommands(bot))
