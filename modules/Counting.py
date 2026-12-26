"""/counting: staff set up channels where members count together. The rules are in classes/engagement/Counting.py."""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import log_change, send_pages
from classes.engagement import Counting
from classes.kernel import StaffScopes
from classes.kernel.Modules import ENGAGEMENT, ModuleCog
from classes.kernel.Queue import Queue
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import TextChannelOption
from database.database import CountingChannels
from database.transactions.CountingTransactions import CountingTransactions, RESET

SCOPE = StaffScopes.MANAGE_ENGAGEMENT
MODES = [Choice(name=label, value=name) for name, label in Counting.MODES.items()]


async def _announce(channel: discord.TextChannel, text: str) -> None :
	await channel.send(text, allowed_mentions=Counting.SILENT)


def _describe(row: CountingChannels) -> str :
	role = f"<@&{row.ruined_role_id}> for 24 hours" if row.ruined_role_id else "none"
	return f"- Wrong number: {Counting.MODES[row.mode].lower()}\n- Role for whoever ruins the count: {role}"


@app_commands.guild_only()
class CountingCommands(ModuleCog, GroupCog, name="counting", description="Channels where members count together") :
	"""Set up channels where members count together, and see how far they got."""
	module = ENGAGEMENT

	def __init__(self, bot: Bot) :
		self.bot = bot

	@staticmethod
	async def _find(interaction: discord.Interaction, channel: discord.TextChannel | None,
	                staff: bool = True) -> CountingChannels | None :
		"""The counting channel that was picked, or the one the command is used in. Otherwise says why not."""
		channel = channel or interaction.channel
		if staff and not StaffScopes.has_scope(interaction.user, SCOPE, channel) :
			await say(interaction, f"You can't change the count in {channel.mention}.")
			return None
		row = CountingTransactions().get(channel.id)
		if row is None or row.server_id != interaction.guild.id :
			await say(interaction, f"Nobody counts in {channel.mention}. Set it up with `/counting setup`.")
			return None
		return row

	@staticmethod
	async def _role_ok(interaction: discord.Interaction, role: discord.Role | None) -> bool :
		if role is None or role.is_default() :
			return True
		why = Counting.role_refusal(interaction.user, role)
		if why :
			await say(interaction, why)
		return why is None

	@app_commands.command(name="setup", description="Make a channel a counting channel")
	@app_commands.describe(channel="Where members will count", wrong_number="What a wrong number does (default: start again)",
	                       ruined_role="A role for whoever ruins the count, for 24 hours")
	@app_commands.choices(wrong_number=MODES)
	@StaffScopes.require_scope(SCOPE)
	async def setup_channel(self, interaction: discord.Interaction, channel: TextChannelOption,
	                        wrong_number: Choice[str] | None = None, ruined_role: discord.Role | None = None) :
		"""
		Members count up from 1 in this channel, one number per message, and never twice in a row.

		- The right number gets a ✅.
		- A wrong number gets a ❌ and the count starts again at 1. You can also have wrong numbers only deleted.
		- A second number in a row by the same person is deleted; the count goes on.
		- Messages that aren't a number are left alone.
		- If the latest number is edited or deleted, I post it again.

		Whoever ruins the count can get a role for 24 hours. It can't be a role with staff permissions.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		- Me: View Channel, Send Messages, Add Reactions, Read Message History and Manage Messages in the channel, and
		  Manage Roles for the role
		"""
		if not StaffScopes.has_scope(interaction.user, SCOPE, channel) :
			await say(interaction, f"You can't set up counting in {channel.mention}.")
			return
		if missing := check_missing_channel_permissions(channel, Counting.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=channel, purpose="run a counting channel")
			return
		if not await self._role_ok(interaction, ruined_role) :
			return
		role_id = ruined_role.id if ruined_role and not ruined_role.is_default() else None
		mode = wrong_number.value if wrong_number else RESET
		if not CountingTransactions().add(channel.id, interaction.guild.id, mode, role_id) :
			await say(interaction, f"Members already count in {channel.mention}. Change it with `/counting settings`.")
			return
		Counting.forget()
		Queue().add(_announce(channel, "🔢 This is a counting channel now. Count up one number at a time, and never twice "
		                               "in a row. Start at **1**."), priority=2)
		log_change(interaction, "counting", f"set up in {channel.mention}")
		await say(interaction, f"Members can now count in {channel.mention}.\n"
		                       f"{_describe(CountingTransactions().get(channel.id))}")

	@app_commands.command(name="settings", description="See or change how a counting channel works")
	@app_commands.describe(channel="The counting channel (default: here)", wrong_number="What a wrong number does",
	                       ruined_role="The role for whoever ruins the count; pick @everyone for none")
	@app_commands.choices(wrong_number=MODES)
	@StaffScopes.require_scope(SCOPE)
	async def settings(self, interaction: discord.Interaction, channel: TextChannelOption | None = None,
	                   wrong_number: Choice[str] | None = None, ruined_role: discord.Role | None = None) :
		"""
		Shows how the channel works. With `wrong_number` or `ruined_role`, changes that; the count itself stays. Members who have the old role still lose it after their 24 hours.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		"""
		row = await self._find(interaction, channel)
		if row is None or not await self._role_ok(interaction, ruined_role) :
			return
		changes = {}
		if wrong_number :
			changes["mode"] = wrong_number.value
		if ruined_role :
			changes["ruined_role_id"] = None if ruined_role.is_default() else ruined_role.id
		if changes :
			CountingTransactions().set(row.channel_id, **changes)
			row = CountingTransactions().get(row.channel_id)
			log_change(interaction, "counting", f"changed in <#{row.channel_id}>")
		await say(interaction, f"{'Changed. ' if changes else ''}Counting in <#{row.channel_id}>:\n{_describe(row)}")

	@app_commands.command(name="reset", description="Start the count again, or set it to a number")
	@app_commands.describe(channel="The counting channel (default: here)",
	                       number="The number the count is at; members go on with the next one (default: 0)")
	@StaffScopes.require_scope(SCOPE)
	async def reset(self, interaction: discord.Interaction, channel: TextChannelOption | None = None,
	                number: app_commands.Range[int, 0, Counting.MAX_NUMBER] = 0) :
		"""
		Starts the count again at 1. With `number`, sets the count to that number, for example to put it back after a mistake, or when members went on counting while I was offline. The high score stays.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		"""
		row = await self._find(interaction, channel)
		if row is None :
			return
		CountingTransactions().set(row.channel_id, current=number, last_counter_id=None, last_message_id=None)
		where = interaction.guild.get_channel(row.channel_id)
		Queue().add(_announce(where, f"🔢 Staff set the count to {number}. The next number is **{number + 1}**."), priority=2)
		log_change(interaction, "counting", f"set to {number} in <#{row.channel_id}>, was {row.current}")
		await say(interaction, f"The count in <#{row.channel_id}> is now at {number}. It was at {row.current}.")

	@app_commands.command(name="stop", description="Stop counting in a channel")
	@app_commands.describe(channel="The counting channel (default: here)")
	@StaffScopes.require_scope(SCOPE)
	async def stop(self, interaction: discord.Interaction, channel: TextChannelOption | None = None) :
		"""
		Makes it an ordinary channel again. The messages stay, but the count and the high score are deleted.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		"""
		row = await self._find(interaction, channel)
		if row is None :
			return
		CountingTransactions().remove(row.channel_id)
		Counting.forget()
		log_change(interaction, "counting", f"stopped in <#{row.channel_id}>")
		await say(interaction, f"<#{row.channel_id}> is no longer a counting channel. The count was at {row.current}, the high "
		                       f"score {row.high_score}.")

	@app_commands.command(name="stats", description="See how far the count is, and the high score")
	async def stats(self, interaction: discord.Interaction) :
		"""
		Shows the count and the high score of every counting channel you can see.

		**Permissions:**
		- None, available to everyone.
		"""
		lines = []
		for row in CountingTransactions().for_server(interaction.guild.id) :
			channel = interaction.guild.get_channel(row.channel_id)
			if channel is None or not channel.permissions_for(interaction.user).view_channel :
				continue
			when = f", reached {discord.utils.format_dt(row.high_score_at, 'D')}" if row.high_score_at else ""
			lines.append(f"{channel.mention}: at **{row.current}**, so the next number is {row.current + 1}. "
			             f"High score: **{row.high_score}**{when}.")
		await send_pages(interaction, lines or ["There is no counting channel here that you can see."])


async def setup(bot: Bot) :
	await bot.add_cog(CountingCommands(bot))
