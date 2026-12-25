"""/standing: the settings of member standing (classes/standing/). Where staff see it: views/moderation/StandingBlock.py."""
import functools
import logging

import discord
from discord import app_commands
from discord.ext.commands import Bot
from sqlalchemy.exc import SQLAlchemyError

from classes.automation.common import Refused
from classes.kernel.Modules import MODERATION, ModuleCog
from classes.kernel.StaffScopes import require_scope
from classes.roles.RolePicks import say
from classes.standing import Levels, Setup

Days = app_commands.Range[int, 1, 3650]


def _explained(command) :
	"""For a command's method: tells whoever ran it, privately, why nothing happened."""

	@functools.wraps(command)
	async def run(self, interaction: discord.Interaction, *args, **options) :
		try :
			await command(self, interaction, *args, **options)
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
		except SQLAlchemyError as e :
			logging.error(f"/{interaction.command.qualified_name} in {interaction.guild.id}: {type(e).__name__}")
			await say(interaction, "❌ I couldn't read or save that right now. Try again in a moment.")

	return run


def overview(guild_id: int) -> str :
	"""The settings as they count now."""
	limits = Levels.thresholds(guild_id)
	return "\n".join([
		"**Member standing: thresholds**",
		*(f"- {threshold.about}: **{limits[name]}**" + ("" if limits[name] == threshold.default else f" (default {threshold.default})")
		  for name, threshold in Levels.THRESHOLDS.items())])


class StandingCommands(ModuleCog) :
	"""Set up member standing: how staff see at a glance how a member is doing."""
	module = MODERATION

	standing = app_commands.Group(name="standing", description="Set up member standing, for staff only", guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot

	@standing.command(name="settings", description="See or change what each level of member standing takes")
	@app_commands.describe(
		pillar_days="Pillar: days in the server (default 365)",
		pillar_clean="Pillar: days without a case (default 365)",
		pillar_credits="Pillar: solved-answer credits (default 25); 0 for none",
		outstanding_days="Outstanding: days in the server (default 180)",
		outstanding_clean="Outstanding: days without a case (default 180)",
		good_days="Good standing: days in the server (default 30)",
		good_clean="Good standing: days without a case (default 90)",
		watch_points="Watch: from this many infraction points (default 1)",
		watch_days="Watch: how many days a warning counts (default 30)",
		concern_days="Concern: how many days a timeout or kick counts (default 90)",
		repeat_escalations="Repeat offender: this many automatic punishments (default 3)",
		repeat_days="Repeat offender: how many days those count (default 90)",
		reset="Put everything you leave empty back to its default")
	@require_scope("cases.settings")
	@_explained
	async def settings(self, interaction: discord.Interaction, pillar_days: Days | None = None,
	                   pillar_clean: Days | None = None, pillar_credits: app_commands.Range[int, 0, 10000] | None = None,
	                   outstanding_days: Days | None = None, outstanding_clean: Days | None = None,
	                   good_days: Days | None = None, good_clean: Days | None = None,
	                   watch_points: app_commands.Range[int, 1, 1000] | None = None, watch_days: Days | None = None,
	                   concern_days: Days | None = None,
	                   repeat_escalations: app_commands.Range[int, 1, 100] | None = None, repeat_days: Days | None = None,
	                   reset: bool = False) :
		"""
		This isn't available yet.

		Member standing tells staff at a glance how a member is doing: one of seven levels, with everything it's based on.
		Staff who can see cases find it in `/userinfo`, `/history` and `/case view`, and behind the **Standing** button on a
		ticket. It never does anything by itself, nothing is stored, and members only see their own with `/gdpr data`.

		Use the command without options to see the thresholds. The levels, with the defaults, from worst to best:
		- **Repeat offender:** `/escalation` stepped in 3 times in 90 days, or enough points for its kick
		- **Concern:** enough points for a step in `/escalation`, or a timeout or kick in the last 90 days
		- **Watch:** any infraction points, or a warning in the last 30 days
		- **Neutral:** new here, or none of the others
		- **Good standing:** 30 days in the server and no cases in the last 90 days
		- **Outstanding:** 180 days in the server and no cases in the last 180 days
		- **Pillar of the community:** 365 days in the server, no cases in that time, and 25 solved-answer credits

		The first of the bad levels that fits counts. Each good level also needs the ones before it. Cases are warnings,
		timeouts and kicks; notes don't count.

		Permissions:
		- The staff permission `cases.settings`; without staff groups: Manage Server
		"""
		Setup.check_available()
		given = {"pillar_days"        : pillar_days, "pillar_clean" : pillar_clean, "pillar_credits" : pillar_credits,
		         "outstanding_days"   : outstanding_days, "outstanding_clean" : outstanding_clean, "good_days" : good_days,
		         "good_clean"         : good_clean, "watch_points" : watch_points, "watch_days" : watch_days,
		         "concern_days"       : concern_days, "repeat_escalations" : repeat_escalations, "repeat_days" : repeat_days}
		changes = given if reset else {name : value for name, value in given.items() if value is not None}
		if changes :
			Setup.set_thresholds(interaction.user, changes)
		await say(interaction, ("Saved.\n" if changes else "") + overview(interaction.guild.id))


async def setup(bot: Bot) :
	await bot.add_cog(StandingCommands(bot))
