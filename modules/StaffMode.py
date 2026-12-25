"""/staffmode: staff get power for a short time instead of all day (section 17). The work is done in classes/staffmode/.

Only the server owner changes the settings: whoever takes over a staff account could otherwise let themselves in.
"""
import functools
import logging

import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.Modules import ModuleCog, SAFETY, is_enabled
from classes.staffmode import Approvals, Protected, Role, Sessions, Settings, Setup, StrictMode, Watch
from classes.staffmode.Settings import StaffModeError
from classes.support.Transformers import AnyChannelOption, TextChannelOption
from classes.templating import fit
from database.transactions.StaffModeTransactions import StaffModeTransactions
from project.data import BOT_NAME

NO_PINGS = discord.AllowedMentions.none()
ON_OFF = [app_commands.Choice(name="On", value="on"), app_commands.Choice(name="Off", value="off")]
ADD_REMOVE = [app_commands.Choice(name="Add", value="add"), app_commands.Choice(name="Remove", value="remove")]
DURATIONS = [app_commands.Choice(name=label, value=minutes) for minutes, label in Settings.DURATIONS.items()]


async def say(interaction: discord.Interaction, text: str) -> None :
	"""Answers privately, before or after a defer."""
	if interaction.response.is_done() :
		await interaction.followup.send(fit(text), ephemeral=True, allowed_mentions=NO_PINGS)
	else :
		await interaction.response.send_message(fit(text), ephemeral=True, allowed_mentions=NO_PINGS)


def explained(command) :
	"""For a command's method: tells whoever ran it, privately, why nothing happened."""

	@functools.wraps(command)
	async def run(self, interaction: discord.Interaction, *args, **options) :
		try :
			await command(self, interaction, *args, **options)
		except StaffModeError as refused :
			await say(interaction, f"❌ {refused}")
		except SQLAlchemyError as e :
			logging.error(f"/{interaction.command.qualified_name} in {interaction.guild.id}: {type(e).__name__}")
			await say(interaction, "❌ I couldn't read or save that right now. Try again in a moment.")

	return run


async def _permission_sets(interaction: discord.Interaction, typed: str) -> list[app_commands.Choice[str]] :
	guild = interaction.guild
	if guild is None or interaction.user.id != guild.owner_id or not is_enabled(guild.id, SAFETY) :
		return []
	return [app_commands.Choice(name=name, value=name) for name in Setup.templates(guild.id)
	        if typed.lower() in name.lower()][:25]


async def _hidden_channels(interaction: discord.Interaction, typed: str) -> list[app_commands.Choice[str]] :
	"""The channels that staff mode is deleting, for who can undo that."""
	guild = interaction.guild
	if guild is None or not is_enabled(guild.id, SAFETY) or not StrictMode.may_undo(guild, interaction.user) :
		return []
	found = [(row.id, channel.name) for row in StaffModeTransactions().hidden(guild.id)
	         if (channel := guild.get_channel(row.channel_id))]
	return [app_commands.Choice(name=f"#{name}"[:100], value=str(row_id)) for row_id, name in found
	        if typed.lower().lstrip("#") in name.lower()][:25]


@app_commands.guild_only()
class StaffModeCommands(ModuleCog) :
	"""Staff mode: staff get extra permissions for a short time, with approval and a limit on deleting."""
	module = SAFETY

	staffmode = app_commands.Group(name="staffmode", description="Extra permissions for staff, for a short time",
	                               guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot
		self._started = False
		Approvals.register(bot)
		Sessions.register(bot.get_guild)
		StrictMode.register(bot.get_guild)

	@Cog.listener("on_ready")
	async def check_after_a_start(self) :
		"""Sessions that ended while the bot was away end now. Also on servers where the module is off."""
		self._started = True
		await Watch.look_everywhere(self.bot.get_guild)

	@Cog.listener("on_guild_available")
	async def check_after_an_outage(self, guild: discord.Guild) :
		"""Discord sends this at the start too: on_ready does those."""
		if self._started :
			await Watch.look(guild)

	# == For staff ==

	@staffmode.command(name="request", description="Ask for staff mode")
	@app_commands.describe(duration="How long you need it", reason="What you are going to do")
	@app_commands.choices(duration=DURATIONS)
	@explained
	async def request(self, interaction: discord.Interaction, duration: app_commands.Choice[int],
	                  reason: app_commands.Range[str, Sessions.MIN_REASON, Sessions.MAX_REASON]) :
		"""
		If the server wants approval, your request goes to everyone who can approve it. Without an answer within 15 minutes it's
		denied. You get the Staff mode role for the time you chose, and it comes off by itself.

		What you do in staff mode is noted, and a summary goes to the moderation log. If you delete too many channels, roles or
		webhooks, your staff mode ends at once.

		Permissions:
		- A staff role that the server owner chose with `/staffmode requester`
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Approvals.request(interaction.user, duration.value, reason))

	@staffmode.command(name="extend", description="Ask for more time in staff mode")
	@app_commands.describe(duration="How much time to add", reason="Why you need more time")
	@app_commands.choices(duration=DURATIONS)
	@explained
	async def extend(self, interaction: discord.Interaction, duration: app_commands.Choice[int],
	                 reason: app_commands.Range[str, Sessions.MIN_REASON, Sessions.MAX_REASON]) :
		"""
		Needs approval again, if the server wants approval. All together staff mode can't last longer than the server's maximum.

		Permissions:
		- Someone in staff mode
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Approvals.request_extension(interaction.user, duration.value, reason))

	@staffmode.command(name="end", description="End your staff mode, or someone else's")
	@app_commands.describe(member="Whose staff mode; leave empty for your own")
	@explained
	async def end(self, interaction: discord.Interaction, member: discord.User | None = None) :
		"""
		The Staff mode role comes off at once. This also withdraws your open request, or denies someone else's.

		Permissions:
		- Your own: nothing
		- Someone else's: server owner or an approver
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Approvals.end(interaction.user, member.id if member else None))

	@staffmode.command(name="endall", description="End everyone's staff mode now")
	@explained
	async def end_all(self, interaction: discord.Interaction) :
		"""
		Takes the Staff mode role from everyone, and denies every open request. Staff can ask again after this; switch staff
		mode off to prevent that.

		Permissions:
		- Server owner
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Approvals.end_all(interaction.user))

	@staffmode.command(name="delete", description="Premium: hide a channel, and delete it 24 hours later")
	@app_commands.describe(channel="The channel to delete")
	@explained
	async def delete(self, interaction: discord.Interaction, channel: AnyChannelOption) :
		"""
		For servers with strict mode on. Nobody can see the channel any more, and it's deleted 24 hours later. Until then the
		server owner and approvers can undo it. It counts for the delete cap. This is a premium feature.

		Permissions:
		- Someone in staff mode
		- The bot needs Manage Channels and Manage Permissions in the channel
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await StrictMode.hide(interaction.user, channel))

	@staffmode.command(name="undo", description="Keep a channel that staff mode is deleting")
	@app_commands.describe(channel="The hidden channel")
	@app_commands.autocomplete(channel=_hidden_channels)
	@explained
	async def undo(self, interaction: discord.Interaction, channel: str) :
		"""
		The channel gets back the permissions it had, so everyone who could see it can see it again. The button under the
		alert does the same.

		Permissions:
		- Server owner or an approver
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		row_id = int(channel) if channel.isascii() and channel.isdecimal() and len(channel) < 19 else 0
		await say(interaction, await StrictMode.undo(interaction.guild, interaction.user, row_id))

	# == The owner's settings ==

	@staffmode.command(name="setup", description="Start using staff mode")
	@app_commands.describe(role="The staff role that may ask for staff mode",
	                       channel="Where requests are posted; pick one only staff can see")
	@explained
	async def setup(self, interaction: discord.Interaction, role: discord.Role, channel: TextChannelOption | None = None) :
		"""
		Staff don't need Manage Channels all day. With staff mode they ask for it when they need it, someone approves, and they
		get the **Staff mode** role for 15 minutes, 1 hour or 4 hours. I make that role; it can never have Administrator.

		Someone in staff mode who deletes too many channels, roles or webhooks loses the role at once, and I bring the channels
		back. After this, take the powerful permissions away from your normal staff roles: staff mode can't do that for you.

		Permissions:
		- Server owner
		- The bot needs Manage Roles, View Audit Log, and every permission that staff mode gives
		"""
		Setup.owner_only(interaction.user)
		await interaction.response.defer(ephemeral=True, thinking=True)
		text = await Setup.set_up(interaction.user, role, channel)
		await say(interaction, "\n".join([
			text, *self._setup_lines(interaction.guild),
			"Next: name who can approve besides you with `/staffmode approver`, protect your most important channels with "
			"`/staffmode protect`, and take Manage Channels away from your normal staff roles."]))

	@staffmode.command(name="switch", description="Switch staff mode on or off")
	@app_commands.describe(state="On or off")
	@app_commands.choices(state=ON_OFF)
	@explained
	async def switch(self, interaction: discord.Interaction, state: app_commands.Choice[str]) :
		"""
		Off ends everyone's staff mode at once. The settings stay.

		Permissions:
		- Server owner
		"""
		Setup.owner_only(interaction.user)
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Setup.switch(interaction.user, state.value == "on"))

	@staffmode.command(name="requester", description="Choose which staff roles may ask for staff mode")
	@app_commands.describe(action="Add or remove", role="The staff role")
	@app_commands.choices(action=ADD_REMOVE)
	@explained
	async def requester(self, interaction: discord.Interaction, action: app_commands.Choice[str], role: discord.Role) :
		"""
		Members with one of these roles can use `/staffmode request`.

		Permissions:
		- Server owner
		"""
		by = interaction.user
		await say(interaction, Setup.add_requester(by, role) if action.value == "add" else Setup.remove_requester(by, role.id))

	@staffmode.command(name="channel", description="Choose where requests are posted")
	@app_commands.describe(channel="Pick one only staff can see. Leave empty to only send DMs to the approvers")
	@explained
	async def channel(self, interaction: discord.Interaction, channel: TextChannelOption | None = None) :
		"""
		Requests always go to everyone who can approve them by DM, and also to this channel if you pick one.

		Permissions:
		- Server owner
		"""
		await say(interaction, Setup.set_channel(interaction.user, channel))

	@staffmode.command(name="approval", description="Choose whether someone has to approve each request")
	@app_commands.describe(state="On: someone has to approve. Off: staff mode starts at once")
	@app_commands.choices(state=ON_OFF)
	@explained
	async def approval(self, interaction: discord.Interaction, state: app_commands.Choice[str]) :
		"""
		On by default. Nobody can approve their own request, and a request that nobody answers within 15 minutes is denied.

		Permissions:
		- Server owner
		"""
		await say(interaction, Setup.set_approval(interaction.user, state.value == "on"))

	@staffmode.command(name="approver", description="Name a member who can approve staff mode")
	@app_commands.describe(action="Add or remove", member="The member")
	@app_commands.choices(action=ADD_REMOVE)
	@explained
	async def approver(self, interaction: discord.Interaction, action: app_commands.Choice[str], member: discord.User) :
		"""
		You can always approve. A member you name here can approve at once, without a waiting period.

		Permissions:
		- Server owner
		"""
		if action.value == "add" and not isinstance(member, discord.Member) :
			raise StaffModeError("They aren't in this server.")
		await say(interaction, Setup.add_approver(interaction.user, member) if action.value == "add"
		else Setup.remove_approver(interaction.user, member.id))

	@staffmode.command(name="approverrole", description="Choose a role whose members can approve staff mode")
	@app_commands.describe(role="The role; leave empty for none")
	@explained
	async def approver_role(self, interaction: discord.Interaction, role: discord.Role | None = None) :
		"""
		Members can approve once they have had the role for the waiting period: 24 hours, or more if you choose so. When someone
		gets the role, you get an alert.

		Permissions:
		- Server owner
		"""
		await say(interaction, Setup.set_approver_role(interaction.user, role))

	@staffmode.command(name="waiting", description="Make new members of the approver role wait longer")
	@app_commands.describe(hours="Hours before they can approve. This can only go up")
	@explained
	async def waiting(self, interaction: discord.Interaction,
	                  hours: app_commands.Range[int, Settings.MIN_WAITING, Settings.MAX_WAITING]) :
		"""
		Someone who gets hold of a staff account could give themselves the approver role. The waiting period gives you time to
		notice, so it can only go up.

		Permissions:
		- Server owner
		"""
		await say(interaction, Setup.set_waiting(interaction.user, hours))

	@staffmode.command(name="cap", description="Choose how much someone in staff mode can delete")
	@app_commands.describe(deletions="Channels, roles and webhooks together", minutes="Within how many minutes")
	@explained
	async def cap(self, interaction: discord.Interaction, deletions: app_commands.Range[int, 1, Settings.MAX_CAP],
	              minutes: app_commands.Range[int, Settings.MIN_WINDOW, Settings.MAX_WINDOW] | None = None) :
		"""
		2 within 10 minutes by default. One more, and their staff mode ends and I bring back the channels they deleted. Roles
		and webhooks count, but can't be brought back. The cap can't be switched off.

		Permissions:
		- Server owner
		- The bot needs View Audit Log and Manage Channels
		"""
		await say(interaction, Setup.set_cap(interaction.user, deletions, minutes))

	@staffmode.command(name="maximum", description="Choose how long staff mode can last")
	@app_commands.describe(duration="The longest staff mode can last, extensions included")
	@app_commands.choices(duration=DURATIONS)
	@explained
	async def maximum(self, interaction: discord.Interaction, duration: app_commands.Choice[int]) :
		"""
		1 hour by default. Staff choose a duration up to this when they ask.

		Permissions:
		- Server owner
		"""
		await say(interaction, Setup.set_maximum(interaction.user, duration.value))

	@staffmode.command(name="permissions", description="Choose what staff mode allows")
	@app_commands.describe(choice="A set from the list, or one of your own permission templates")
	@app_commands.autocomplete(choice=_permission_sets)
	@explained
	async def permissions(self, interaction: discord.Interaction, choice: str) :
		"""
		**channels** by default: Manage Channels. Your own templates (`/permissions template create`) work too: staff mode then
		allows everything that the template allows to anyone. Only permissions for channels count, so never Administrator.

		Only pick a set with Manage Roles if your staff need it: with it, someone can also manage roles that are below theirs.

		Permissions:
		- Server owner
		"""
		Setup.owner_only(interaction.user)
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Setup.set_permissions(interaction.user, choice))

	@staffmode.command(name="protect", description="Protect a channel or category from staff mode")
	@app_commands.describe(action="Add or remove", channel="The channel, or a category for every channel in it")
	@app_commands.choices(action=ADD_REMOVE)
	@explained
	async def protect(self, interaction: discord.Interaction, action: app_commands.Choice[str], channel: AnyChannelOption) :
		"""
		Nobody in staff mode can change or delete a protected channel: Discord itself blocks it. Good for your rules,
		announcements and logs. New channels in a protected category are protected too.

		It doesn't take away what someone can do through their other roles.

		Permissions:
		- Server owner
		- The bot needs Manage Channels and Manage Permissions in the channel
		"""
		Setup.owner_only(interaction.user)
		await interaction.response.defer(ephemeral=True, thinking=True)
		work = Setup.protect if action.value == "add" else Setup.unprotect
		await say(interaction, await work(interaction.user, channel))

	@staffmode.command(name="strict", description="Premium: channels are only deleted through the bot, a day later")
	@app_commands.describe(state="On or off")
	@app_commands.choices(state=ON_OFF)
	@explained
	async def strict(self, interaction: discord.Interaction, state: app_commands.Choice[str]) :
		"""
		The Staff mode role then loses Manage Channels and Manage Permissions. Staff use `/staffmode delete` instead: it hides a
		channel, and deletes it 24 hours later unless you or an approver undo it. This is a premium feature.

		Permissions:
		- Server owner
		"""
		Setup.owner_only(interaction.user)
		await interaction.response.defer(ephemeral=True, thinking=True)
		await say(interaction, await Setup.set_strict(interaction.user, state.value == "on"))

	# == Looking ==

	@staffmode.command(name="status", description="See how staff mode is set up")
	@explained
	async def status(self, interaction: discord.Interaction) :
		"""
		Shows the settings, and whether anything is wrong with the Staff mode role.

		Permissions:
		- Server owner, an approver, or a member who may ask for staff mode
		"""
		guild, member = interaction.guild, interaction.user
		mine = {role.id for role in member.roles}
		if member.id != guild.owner_id and member.id not in Settings.approvers(guild.id) and not mine & {
			*Settings.requesters(guild.id), Settings.approver_role(guild.id)} :
			raise StaffModeError("Only the server owner, approvers and staff who can ask for staff mode can see this.")
		await say(interaction, "\n".join(self._setup_lines(guild)))

	@staticmethod
	def _setup_lines(guild: discord.Guild) -> list[str] :
		guild_id, role_id, channel = guild.id, Settings.approver_role(guild.id), Settings.channel(guild)
		by_name = "".join(f", <@{user_id}>" for user_id in sorted(Settings.approvers(guild_id)))
		by_role = f", and <@&{role_id}> after {Settings.waiting_hours(guild_id)} hours" if role_id else ""
		lines = [
			f"**Staff mode:** {'on' if Settings.is_on(guild_id) else 'off'}",
			f"**Who can ask:** {Setup.named(Settings.requesters(guild_id))}",
			f"**Approval:** needed, from the server owner{by_name}{by_role}" if Settings.needs_approval(guild_id) else
			"**Approval:** ⚠️ not needed, staff mode starts at once",
			f"**Requests:** by DM{f' and in {channel.mention}' if channel else ''}",
			f"**Lasts:** {Settings.DURATIONS[Settings.maximum(guild_id)]} at most",
			f"**Allows:** {Setup.describe_permissions(guild_id)}",
			f"**Delete cap:** {Setup.describe_cap(guild_id)}",
			f"**Protected:** {', '.join(channel.mention for channel in Protected.picked(guild)) or 'no channels yet'}"]
		now = [f"<@{user_id}> (until {discord.utils.format_dt(row.ends_at, 't')})" for user_id, row in
		       Sessions.running(guild_id).items()]
		lines.append(f"**In staff mode now:** {', '.join(now) or 'nobody'}")
		if why := Role.problem(guild) :
			lines.append(f"❗ {why}")
		if not guild.me.guild_permissions.view_audit_log :
			lines.append(f"❗ {BOT_NAME} needs **View Audit Log** to see what someone in staff mode deletes. Without it the delete "
			             f"cap can't work, so nobody gets staff mode.")
		return lines


async def setup(bot: Bot) :
	await bot.add_cog(StaffModeCommands(bot))
