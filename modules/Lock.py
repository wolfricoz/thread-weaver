"""/lock, /unlock and /schedule lock: make a channel read-only, now or at set hours. The work is done in
classes/utility/ChannelLocks.py and LockSchedules.py."""
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, Cog, GroupCog

from classes.automation.common import Refused, log_change, send_pages
from classes.automod import Engine
from classes.kernel import ServerTime
from classes.kernel.Modules import ModuleCog, UTILITY
from classes.kernel.StaffScopes import LOCK_CHANNELS, has_scope, require_scope
from classes.permissions.Overrides import with_inside
from classes.roles.RolePicks import say
from classes.safety import Lockdown
from classes.safety.Lockdown import LockdownError
from classes.support import ClockTimes, Durations
from classes.support.Transformers import AnyChannelOption
from classes.templating import fit
from classes.utility import ChannelLocks, LockSchedules
from classes.utility.LockTexts import failures

MAX_MESSAGE = 1000
SHOWN = 5


def may_lock(member: discord.Member, target: discord.abc.GuildChannel | None) -> bool :
	"""Whether they can lock this channel, or every channel in this category."""
	return target is not None and all(has_scope(member, LOCK_CHANNELS, one) for one in with_inside([target], True))


async def target_for(interaction: discord.Interaction,
                     channel: discord.abc.GuildChannel | None) -> discord.abc.GuildChannel | None :
	"""The channel or category to lock: the one that was picked, or this one. None after saying why not: the member needs
	the scope there, and for a category in every channel in it."""
	target = channel or interaction.channel
	if not isinstance(target, discord.abc.GuildChannel) :
		await say(interaction, "A thread or forum post can't be locked with this. Use `/post lock` for a post, or pick a "
		                       "channel.")
		return None
	closed = [one for one in with_inside([target], True) if not has_scope(interaction.user, LOCK_CHANNELS, one)]
	if closed :
		names = ", ".join(one.mention for one in closed[:SHOWN]) + ("…" if len(closed) > SHOWN else "")
		await say(interaction, f"You can't lock or unlock {names}. Nothing was changed.")
		return None
	return target


async def message_problem(interaction: discord.Interaction, *texts: str | None) -> bool :
	"""Whether automod refuses a text that I would post for them. Says so."""
	for text in filter(None, texts) :
		if problem := await Engine.text_problem(interaction.user, text) :
			await say(interaction, f"I can't post that message: {problem[0].lower()}{problem[1 :]}")
			return True
	return False


class LockCommands(ModuleCog) :
	"""Make a channel read-only, and open it again."""
	module = UTILITY

	def __init__(self, bot: Bot) :
		self.bot = bot
		ChannelLocks.register(bot.get_guild)

	@app_commands.command(name="lock", description="Make a channel read-only, or every channel in a category")
	@app_commands.describe(channel="The channel or category (default: here)",
	                       duration="How long, such as 30m, 2h or 1d (default: until /unlock)",
	                       reason="For the log; members don't see it", message="A message to post in the channel")
	@app_commands.guild_only()
	@require_scope(LOCK_CHANNELS)
	async def lock(self, interaction: discord.Interaction, channel: AnyChannelOption | None = None,
	               duration: str | None = None, reason: app_commands.Range[str, 1, ChannelLocks.MAX_REASON] | None = None,
	               message: app_commands.Range[str, 1, MAX_MESSAGE] | None = None) :
		"""
		Members can still read, but not post, react, start threads or talk. Staff roles that the channel explicitly allows to post, and Administrators, can still do that. `/unlock` puts the permissions back exactly as they were.

		With `duration` it opens by itself, also when I was restarted in between. Lock a channel again to change how long it lasts. A channel in a locked category that was locked already stays locked for the longer of the two.

		To lock the whole server, use `/panic on`.

		**Permissions:**
		- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
		- Me: View Channel, Manage Channels and Manage Roles, and the permissions that I take away
		"""
		target = await target_for(interaction, channel)
		if target is None or await message_problem(interaction, message) :
			return
		until = None
		if duration :
			length = Durations.parse(duration)
			if length is None or not ChannelLocks.MIN_TIME <= length <= ChannelLocks.MAX_TIME :
				await say(interaction, "I don't understand that duration. Write it like `30m`, `2h` or `1d 12h`, for at most a year.")
				return
			until = datetime.now(timezone.utc) + length
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			text = await ChannelLocks.lock(interaction.guild, target, interaction.user.id, until=until, reason=reason or "",
			                               message=message or "")
		except LockdownError as refused :
			text = f"❌ {refused}"
		await say(interaction, fit(text))

	@app_commands.command(name="unlock", description="Open a locked channel, or every channel in a category")
	@app_commands.describe(channel="The channel or category (default: here)", message="A message to post in the channel")
	@app_commands.guild_only()
	@require_scope(LOCK_CHANNELS)
	async def unlock(self, interaction: discord.Interaction, channel: AnyChannelOption | None = None,
	                 message: app_commands.Range[str, 1, MAX_MESSAGE] | None = None) :
		"""
		Puts the permissions back exactly as they were before `/lock`, and cancels its timer. A channel that a schedule locked opens too, until its next hours begin (`/schedule lock`). If panic mode or raid protection is on, the channel stays closed until that ends; I'll tell you.

		**Permissions:**
		- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
		"""
		target = await target_for(interaction, channel)
		if target is None or await message_problem(interaction, message) :
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			text = await ChannelLocks.unlock(interaction.guild, target, interaction.user.id, message or "")
		except LockdownError as refused :
			text = f"❌ {refused}"
		await say(interaction, fit(text))


@app_commands.guild_only()
class ScheduleCommands(ModuleCog, GroupCog, name="schedule", description="Do things at set hours") :
	"""Lock channels at set hours, on the days you choose."""
	module = UTILITY
	locks = app_commands.Group(name="lock", description="Channels that are read-only at set hours")

	def __init__(self, bot: Bot) :
		self.bot = bot
		LockSchedules.register(bot.get_guild)

	@Cog.listener("on_ready")
	async def on_ready(self) :
		LockSchedules.resume(self.bot.get_guild)

	async def _schedules(self, interaction: discord.Interaction, current: str) -> list[Choice[str]] :
		found = [Choice(name=f"{getattr(guild_channel, 'name', '?')}: {LockSchedules.describe(row)}"[:100], value=str(row.id))
		         for row in LockSchedules.for_guild(interaction.guild)
		         if may_lock(interaction.user, guild_channel := interaction.guild.get_channel(row.channel_id))]
		return [choice for choice in found if current.lower() in choice.name.lower()][:25]

	@locks.command(name="add", description="Lock a channel, or every channel in a category, at set hours")
	@app_commands.describe(lock="When it locks, on this server's clock, such as 22:00", unlock="When it opens, such as 07:00",
	                       channel="The channel or category (default: here)",
	                       days="The days it locks on, such as mon-fri or sat, sun (default: every day)",
	                       lock_message="A message to post when it locks", unlock_message="A message to post when it opens")
	@require_scope(LOCK_CHANNELS)
	async def add(self, interaction: discord.Interaction, lock: str, unlock: str, channel: AnyChannelOption | None = None,
	              days: app_commands.Range[str, 1, 100] | None = None,
	              lock_message: app_commands.Range[str, 1, MAX_MESSAGE] | None = None,
	              unlock_message: app_commands.Range[str, 1, MAX_MESSAGE] | None = None) :
		"""
		The channel becomes read-only at the lock time and opens at the unlock time, the same way as `/lock` and `/unlock`. An unlock time that is earlier than the lock time is on the next day: Friday from 22:00 to 07:00 ends on Saturday.

		Times are in this server's time zone (`/config timezone`), also in summer time. If I was offline when a channel had to lock or open, I do it when I'm back. `/unlock` opens a channel early; it locks again the next time.

		Free servers can have 3 scheduled locks. Premium has no limit.

		**Permissions:**
		- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
		- Me: View Channel, Manage Channels and Manage Roles, and the permissions that I take away
		"""
		begin, end = ClockTimes.parse_time(lock), ClockTimes.parse_time(unlock)
		if begin is None or end is None :
			await say(interaction, "I don't understand that time. Write it like `22:00` or `10:30 pm`.")
			return
		chosen = ClockTimes.parse_days(days or "daily")
		if chosen is None :
			await say(interaction, "I don't understand those days. Write them like `mon-fri`, `sat, sun` or `daily`.")
			return
		target = await target_for(interaction, channel)
		if target is None or await message_problem(interaction, lock_message, unlock_message) :
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			row = LockSchedules.add(interaction.guild, target, begin, end, chosen, lock_message or "", unlock_message or "")
		except Refused as refused :
			await say(interaction, str(refused))
			return
		log_change(interaction, "scheduled lock", f"{target.mention} {LockSchedules.describe(row)}")
		await say(interaction, fit("\n".join(await self._added(interaction.guild, target, row))))

	async def _added(self, guild: discord.Guild, target: discord.abc.GuildChannel, row) -> list[str] :
		"""What to say about a new schedule, after doing what it says for this moment."""
		failed = await LockSchedules.apply(guild)
		zone = ServerTime.zone_name(guild.id)
		lines = [f"{target.mention} locks {LockSchedules.describe(row)} ({zone}" + (
			"; `/config timezone` changes that)." if zone == ServerTime.UTC else ").")]
		if not LockSchedules.is_running(row) :
			lines.append(f"The first time is {discord.utils.format_dt(LockSchedules.next_lock(row), 'f')}.")
			lines += failures(Lockdown.problems(guild, [target]), "lock", "At this moment I can't")
		elif failed is None :
			lines.append("⚠️ Those hours are now, but I can't lock it at the moment. I'll try again in a few minutes.")
		else :
			lines.append("Those hours are now, so it started right away.")
			lines += failures(failed, "lock")
		if open_still := Lockdown.still_open(guild) :
			lines.append(f"⚠️ Members can still do this, because I don't have the permission myself: {', '.join(open_still)}.")
		return lines

	@locks.command(name="remove", description="Remove a scheduled lock")
	@app_commands.describe(schedule="Pick it from the list")
	@app_commands.autocomplete(schedule=_schedules)
	@require_scope(LOCK_CHANNELS)
	async def remove(self, interaction: discord.Interaction, schedule: str) :
		"""
		Removes the schedule. If it keeps the channel locked at this moment, the channel opens.

		**Permissions:**
		- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
		"""
		guild = interaction.guild
		row = next((row for row in LockSchedules.for_guild(guild) if str(row.id) == schedule), None)
		if row is None :
			await say(interaction, "There is no such scheduled lock. Pick one from the list.")
			return
		target = await target_for(interaction, guild.get_channel(row.channel_id))
		if target is None :
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		LockSchedules.remove(guild, row)
		log_change(interaction, "scheduled lock", f"removed: {target.mention} {LockSchedules.describe(row)}")
		failed = await LockSchedules.apply(guild)
		lines = [f"The scheduled lock of {target.mention} ({LockSchedules.describe(row)}) is removed."]
		if failed is None :
			lines.append("⚠️ I can't open channels at the moment. If it's locked, I'll try again in a few minutes.")
		await say(interaction, fit("\n".join(lines + failures(failed or [], "open"))))

	@locks.command(name="list", description="See this server's scheduled locks")
	@require_scope(LOCK_CHANNELS)
	async def list_schedules(self, interaction: discord.Interaction) :
		"""
		Shows which channels lock at which hours, when that happens next, and which schedules are paused because the server no longer has premium. You only see the channels that you can lock.

		**Permissions:**
		- Manage Channels, or a staff group that can lock channels
		"""
		guild, lines = interaction.guild, []
		rows = LockSchedules.for_guild(guild)
		for row in rows :
			if not may_lock(interaction.user, guild.get_channel(row.channel_id)) :
				continue
			if LockSchedules.is_running(row) :
				state = "now"
			elif not LockSchedules.is_active(row, rows) :
				state = "paused: this needs premium"
			else :
				state = f"next: {discord.utils.format_dt(LockSchedules.next_lock(row), 'f')}"
			lines.append(f"- <#{row.channel_id}>: {LockSchedules.describe(row)} ({state})")
		if lines :
			lines.insert(0, f"Times are in {ServerTime.zone_name(guild.id)}.")
		await send_pages(interaction, lines or ["There are no scheduled locks here. Add one with `/schedule lock add`."])


async def setup(bot: Bot) :
	await bot.add_cog(ScheduleCommands(bot))
	await bot.add_cog(LockCommands(bot))
