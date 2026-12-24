"""/automod: rules that check every message, and who broke them (section 03, runbook items 03-4 to 03-7).

The rules are in classes/automod/Rules.py, the kinds of rule in classes/automod/rules, and the engine that runs them in
classes/automod/Engine.py.
"""
from datetime import timedelta

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog

from classes.automation.common import Refused, log_change
from classes.automod import Infractions, Rules
from classes.automod.rules import TYPES
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import AUTOMOD, ModuleCog
from classes.kernel.StaffScopes import MANAGE_AUTOMOD, require_scope
from classes.support import Durations
from data.enums.AutoMod import ACTION_LABELS, Action
from database.database import AutomodRules
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.automod.RuleForm import RuleForm
from views.automod.RulePanel import RulePanel, summary
from views.moderation.CaseLayout import CaseLayout

KINDS = [Choice(name=rule.label, value=kind) for kind, rule in TYPES.items()]
ACTIONS = [Choice(name=label, value=action.value) for action, label in ACTION_LABELS.items()]
NO_PINGS = discord.AllowedMentions.none()


async def _say(interaction: discord.Interaction, text: str) -> None :
	await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS)


async def _rules(interaction: discord.Interaction, current: str) -> list[Choice[int]] :
	"""Autocomplete: the server's rules."""
	found = [Choice(name=f"{Rules.title(row)}: {Rules.action_text(row)}"[:100], value=row.id)
	         for row in AutoModRuleTransactions().for_server(interaction.guild_id)]
	return [choice for choice in found if str(current).lower() in choice.name.lower()][:25]


def _length(typed: str | None) -> timedelta | None :
	if typed is None :
		return None
	length = Durations.parse(typed)
	if length is None :
		raise Refused("I don't understand that duration. Use something like `30m`, `12h`, `7d` or `1d 12h`.")
	return length


@app_commands.guild_only()
class AutoModCommands(ModuleCog, GroupCog, name="automod", description="Rules that check every message") :
	"""Rules that check every message, and who broke them."""
	module = AUTOMOD

	rule = app_commands.Group(name="rule", description="Make, change and remove automod rules")

	def __init__(self, bot: Bot) :
		self.bot = bot

	@staticmethod
	async def _show(interaction: discord.Interaction, row: AutomodRules) -> None :
		await interaction.response.send_message(summary(row, interaction.guild), view=RulePanel(interaction.user, row),
		                                        ephemeral=True, allowed_mentions=NO_PINGS)

	@rule.command(name="add", description="Make a rule that every message is checked with")
	@app_commands.describe(kind="What it looks for", action="What happens to a message that breaks it, and its author",
	                       duration="For a timeout: how long, such as 1h or 1d (at most 28 days)")
	@app_commands.choices(kind=KINDS, action=ACTIONS)
	@require_scope(MANAGE_AUTOMOD)
	async def add(self, interaction: discord.Interaction, kind: Choice[str], action: Choice[str] | None = None,
	              duration: str | None = None) :
		"""
		Asks for the settings of that kind of rule, then shows the rule with menus for the channels and roles it skips. You
		can have several rules of the same kind, for example a list of words that is only logged and one that gets a
		timeout. Without an `action` you get what suits the kind of rule.

		**Kinds of rule:** words and regexes, invites to other servers, links, phishing links, mass mentions, floods, repeated
		messages, capitals, emoji, attachments, zalgo and invisible text, spam bots (the same image several times), and
		channels for only media or only text.

		Every action except *only log it* also deletes the message. Warnings, timeouts and kicks are cases: they show in
		`/history` and count for `/escalation`. If a message breaks several rules, only the strongest action happens.

		Rules check new and edited messages, also in threads. They skip staff (the staff permission `automod.exempt`;
		without staff groups: Manage Messages, Manage Channels or Manage Server), bots, webhooks and the channels in
		`/config ignore`. Hits go to the moderation log. The checks you set per forum with `/forum` run as well.

		**Permissions:**
		- The staff permission `automod.manage`; without staff groups: Manage Server
		- The bot needs Manage Messages, and Timeout Members or Kick Members for those actions
		"""
		chosen = action.value if action else None
		try :
			length = _length(duration)
			if length is not None and (chosen or TYPES[kind.value].action) != Action.TIMEOUT :
				raise Refused("Only a timeout has a duration.")
		except Refused as refused :  # before the form, so nobody fills it in for nothing
			await _say(interaction, f"❌ {refused}")
			return

		async def save(submitted: discord.Interaction, typed: dict[str, str]) -> None :
			row = Rules.add(submitted.guild.id, kind.value, Rules.read_settings(kind.value, typed), chosen, length)
			log_change(submitted, f"automod rule {Rules.title(row)}", "added")
			await self._show(submitted, row)

		if TYPES[kind.value].fields :
			await interaction.response.send_modal(RuleForm(kind.value, save))
			return
		try :
			await save(interaction, {})
		except Refused as refused :
			await _say(interaction, f"❌ {refused}")

	@rule.command(name="edit", description="Change a rule: its settings, action, and who and where it skips")
	@app_commands.describe(rule="The rule", action="What happens to a message that breaks it, and its author",
	                       duration="For a timeout: how long, such as 1h or 1d (at most 28 days)")
	@app_commands.choices(action=ACTIONS)
	@app_commands.autocomplete(rule=_rules)
	@require_scope(MANAGE_AUTOMOD)
	async def edit(self, interaction: discord.Interaction, rule: int, action: Choice[str] | None = None,
	               duration: str | None = None) :
		"""
		Changes what you fill in, then shows the rule with menus for the channels and roles it skips, and buttons to change
		its settings or turn it off or on.

		**Permissions:**
		- The staff permission `automod.manage`; without staff groups: Manage Server
		"""
		try :
			row = Rules.change(interaction.guild.id, rule, action=action.value if action else None,
			                   duration=_length(duration))
		except Refused as refused :
			await _say(interaction, f"❌ {refused}")
			return
		if row.rule_type not in TYPES :
			await _say(interaction, "I don't have this kind of rule any more. Remove it with `/automod rule remove`.")
			return
		if action is not None or duration is not None :
			log_change(interaction, f"automod rule {Rules.title(row)}", Rules.action_text(row))
		await self._show(interaction, row)

	@rule.command(name="remove", description="Remove a rule")
	@app_commands.describe(rule="The rule")
	@app_commands.autocomplete(rule=_rules)
	@require_scope(MANAGE_AUTOMOD)
	async def remove(self, interaction: discord.Interaction, rule: int) :
		"""
		Removes a rule for good. To stop it for a while, use `/automod rule edit` and turn it off. What members did stays in
		their history.

		**Permissions:**
		- The staff permission `automod.manage`; without staff groups: Manage Server
		"""
		row = AutoModRuleTransactions().get(interaction.guild.id, rule)
		if row is None or not Rules.remove(interaction.guild.id, rule) :
			await _say(interaction, "There's no such rule. See `/automod rule list`.")
			return
		log_change(interaction, f"automod rule {Rules.title(row)}", None)
		await _say(interaction, f"Removed the rule **{Rules.title(row)}**.")

	@rule.command(name="list", description="List the rules")
	@require_scope(MANAGE_AUTOMOD)
	async def list_all(self, interaction: discord.Interaction) :
		"""
		Lists this server's rules with what each one does. The checks per forum are in `/forum`.

		**Permissions:**
		- The staff permission `automod.manage`; without staff groups: Manage Server
		"""
		rows = AutoModRuleTransactions().for_server(interaction.guild.id)
		if not rows :
			await _say(interaction, "This server has no automod rules. Make one with `/automod rule add`.")
			return
		lines = [f"## Automod rules ({len(rows)})"]
		for row in rows :
			skips = [f"{len(ids)} {what}{'s' if len(ids) != 1 else ''}"
			         for what, ids in (("role", row.role_ids), ("channel", row.channel_ids)) if ids]
			lines.append(f"- **{Rules.title(row)}**{'' if row.enabled else ' (off)'}: {Rules.action_text(row)}"
			             + (f"; skips {' and '.join(skips)}" if skips else ""))
		await interaction.response.send_message(view=CaseLayout(lines), ephemeral=True, allowed_mentions=NO_PINGS)

	@app_commands.command(name="infractions", description="Show which automod rules someone broke")
	@app_commands.describe(user="Whose; they may have left")
	@require_scope("cases.view")
	async def infractions(self, interaction: discord.Interaction, user: discord.User) :
		"""
		Lists the automod rules someone broke, newest first: which rule, where, when and what happened. What they wrote is
		never stored. The latest ones are also in `/history`. Only you see the answer.

		**Permissions:**
		- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members
		"""
		lines = Infractions.lines(interaction.guild, user, Infractions.MAX_LISTED) or ["Automod has nothing about them."]
		await interaction.response.send_message(view=CaseLayout([f"## Automod: {user.mention} (`{user.id}`)", *lines]),
		                                        ephemeral=True, allowed_mentions=NO_PINGS)

	@app_commands.command(name="retention", description="Choose how long automod remembers who broke a rule")
	@app_commands.describe(days="30 to 730 days")
	@require_scope(MANAGE_AUTOMOD)
	async def retention(self, interaction: discord.Interaction,
	                    days: app_commands.Range[int, Infractions.MIN_DAYS, Infractions.MAX_DAYS]) :
		"""
		After this many days, automod forgets that someone broke a rule. It's a year if you never set it, and at most two
		years. What led to a warning, timeout or kick is kept for as long as that case. Older ones are deleted once a day.

		**Permissions:**
		- The staff permission `automod.manage`; without staff groups: Manage Server
		"""
		ConfigData().add_key(interaction.guild.id, ConfigMapping.AUTOMOD_RETENTION_DAYS, str(days), overwrite=True)
		log_change(interaction, ConfigMapping.AUTOMOD_RETENTION_DAYS, str(days))
		await _say(interaction, f"Automod now remembers who broke a rule for {days} days.")


async def setup(bot: Bot) :
	await bot.add_cog(AutoModCommands(bot))
