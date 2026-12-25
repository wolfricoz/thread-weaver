"""Strict mode: a channel is only deleted through the bot, a day after someone asked (runbook item 17-8). Premium.

The Staff mode role then has no Manage Channels (Settings.permissions()). `/staffmode delete` hides the channel instead:

	await StrictMode.hide(member, channel)           # its permissions are saved, then nobody can see it
	await StrictMode.undo(by, row_id)                # the owner or an approver, within 24 hours
	await StrictMode.sweep(guild)                    # deletes what is due, and finishes what a restart interrupted

- A row has one state, and the database decides who changes it: waiting, then restoring or deleting. So an undo at the last
  moment either wins or comes too late, never both.
- Hiding counts for the delete cap. Beyond it the command is refused, so nobody hides a whole server.
- It isn't deleted while staff mode is off or panic mode is on: it waits until that's over. It isn't deleted at all if
  someone made it visible again, protected it, or put channels in it (a category).
- When the cap or anti-nuke stops the member who hid it, it comes back by itself.
- Undoing keeps working when the server's premium ends.
- A snapshot is saved before the real deletion, so `/snapshot restore` can still bring it back for some days.
"""
import json
import logging
import time
from datetime import timedelta

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Scheduler
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions import Overrides, Templates
from classes.permissions.Overrides import Override, ROLE, Target, bits
from classes.permissions.Roles import safe_name
from classes.permissions.Writer import Change, ChangeRefused, PermissionWriter, changes_to_match
from classes.safety import Alerts, Lockdown, Panic, ServerSnapshots, Snapshots
from classes.safety.Background import queued, spawn
from classes.staffmode import Approvals, DeleteCap, Protected, Sessions, Settings
from classes.staffmode.Sessions import log, now
from classes.staffmode.Settings import StaffModeError
from database.database import StaffModePendingDeletes
from database.transactions.StaffModeTransactions import DELETING, RESTORING, WAITING, StaffModeTransactions

DELETE_KIND = "staffmode_delete"
WRITE_KIND = "staffmode_hide"
DELAY = timedelta(hours=24)
RETRY = timedelta(hours=1)
VIEW = bits("view_channel")

# Rows that something is happening to right now, and when finishing an undo failed.
_busy: set[int] = set()
_failed: dict[int, float] = {}


def reset() -> None :
	"""Forgets what is in memory, as a restart does. For tests."""
	_busy.clear()
	_failed.clear()


# == Hiding ==

def _refusal(member: discord.Member, channel: discord.abc.GuildChannel) -> str | None :
	"""Why this member can't have this channel deleted, or None."""
	guild = member.guild
	if not Settings.strict_chosen(guild.id) :
		return "Strict mode is off here. In staff mode you delete channels in Discord itself."
	if not Settings.strict(guild.id) :
		return "Strict mode is only for servers with premium."
	session = Sessions.running(guild.id).get(member.id)
	if session is None or session.ends_at <= now() or Sessions.problem(member) :
		return "You need to be in staff mode for this. Ask for it with `/staffmode request`."
	if not channel.permissions_for(member).view_channel :
		return "You can't see that channel."
	if channel in Protected.channels(guild) :
		return f"{channel.mention} is protected from staff mode."
	if channel in (guild.rules_channel, guild.public_updates_channel) or channel == Settings.channel(guild) :
		return f"{channel.mention} is in use: for your community's rules or updates, or for staff mode's own requests."
	if isinstance(channel, discord.CategoryChannel) and channel.channels :
		return f"There are still channels in {channel.mention}. Move or delete those first."
	if not channel.permissions_for(guild.me).manage_channels :
		return f"I need **Manage Channels** in {channel.mention} to delete it."
	return Lockdown.refusal(guild.id, [channel])


async def hide(member: discord.Member, channel: discord.abc.GuildChannel) -> str :
	"""Hides a channel, to delete it 24 hours later. Returns the reply. Raises StaffModeError."""
	guild = member.guild
	if why := _refusal(member, channel) :
		raise StaffModeError(why)
	if not DeleteCap.has_room(guild, member.id) :
		raise StaffModeError(f"You reached the limit: {Settings.cap(guild.id)} within "
		                     f"{int(Settings.window(guild.id).total_seconds() // 60)} minutes. Try again later.")
	moment = now()
	row = StaffModeTransactions().hide(guild.id, channel.id, member.id, moment, moment + DELAY,
	                                   json.dumps(Overrides.payload(Overrides.read(channel))))
	if row is None :
		raise StaffModeError(f"{channel.mention} is waiting to be deleted already.")
	DeleteCap.count(guild, member.id, Sessions.running(guild.id)[member.id].id, "channel_hide", "channel", channel.id)
	_busy.add(row.id)
	try :
		Scheduler.schedule(guild.id, DELETE_KIND, row.delete_at, target_id=channel.id, details={"row" : row.id})
		why = await _write(guild, Templates.plan(guild, Templates.HIDDEN, [channel]), member.id,
		                   "Hid a channel that staff mode is deleting")
	finally :
		_busy.discard(row.id)
	if why :
		await _put_back(guild, row, WAITING)
		raise StaffModeError(f"I couldn't hide {channel.mention}: {why}. Nothing is deleted.")
	when = discord.utils.format_dt(row.delete_at, "R")
	log(guild, f"{member.mention} had {channel.mention} (**{safe_name(channel.name)}**) hidden. It's deleted {when}.")
	_announce(guild, row, f"🗑️ **Staff mode:** {member.mention} ({safe_name(str(member))}) is deleting the channel "
	                      f"**{safe_name(channel.name)}** ({channel.mention}). Nobody can see it now, and it's deleted {when}. "
	                      f"You and the approvers can undo that until then.")
	return (f"**{safe_name(channel.name)}** is hidden, and deleted {when}. The server owner or an approver can undo that until "
	        f"then.")


async def _write(guild: discord.Guild, changes: list[Change], run_by: int | None, summary: str) -> str | None :
	"""Returns why it failed, or None."""
	try :
		outcome = await PermissionWriter(guild, changes, WRITE_KIND, run_by, summary).start().wait()
	except ChangeRefused as refused :
		return refused.problems[0].reason
	return outcome.failed[0][1] if outcome.failed else None


def _announce(guild: discord.Guild, row: StaffModePendingDeletes, text: str) -> None :
	from views.staffmode.UndoDelete import undo_view  # its button uses this file

	def view() :
		return undo_view(row.id)

	Alerts.send(guild, text, view)
	if (channel := Settings.channel(guild)) and channel != Alerts.channel(guild) :
		spawn(queued(channel.send(text, view=view(), allowed_mentions=discord.AllowedMentions.none())), "telling approvers")


# == Undoing ==

def may_undo(guild: discord.Guild, member: discord.Member | None) -> bool :
	return Approvals.cant_approve(guild, member) is None


async def undo(guild: discord.Guild, member: discord.Member | None, row_id: int) -> str :
	"""The channel gets its permissions back and stays. For the owner and approvers. Raises StaffModeError."""
	if not may_undo(guild, member) :
		raise StaffModeError("Only the server owner and approvers of staff mode can undo this.")
	row = StaffModeTransactions().hidden_row(row_id)
	if row is None or row.server_id != guild.id :
		raise StaffModeError("This channel isn't waiting to be deleted any more.")
	channel = guild.get_channel(row.channel_id)
	if channel is None :
		raise StaffModeError("The channel is gone already. `/snapshot restore` can bring it back.")
	if why := Lockdown.refusal(guild.id, [channel]) :
		raise StaffModeError(why)
	if row.id in _busy or row.state == DELETING :
		raise StaffModeError("Something is happening to this channel right now. Try again in a moment.")
	if why := await _put_back(guild, row, row.state, member.id) :
		raise StaffModeError(f"{channel.mention} won't be deleted, but I couldn't give it its permissions back: {why}. I keep "
		                     f"trying.")
	return f"{channel.mention} is back, with the permissions it had."


async def undo_by(guild: discord.Guild, member_id: int) -> None :
	"""Everything this member had hidden comes back: they were stopped by the cap or by anti-nuke."""
	for row in StaffModeTransactions().hidden(guild.id) :
		if row.hidden_by == member_id and row.state != DELETING and row.id not in _busy :
			await _put_back(guild, row, row.state)


async def _put_back(guild: discord.Guild, row: StaffModePendingDeletes, state: str, run_by: int | None = None) -> str | None :
	"""From `state` to restoring, so it can't be deleted any more, and then its permissions. Returns why that failed: the
	sweep tries again."""
	if state != RESTORING and not StaffModeTransactions().move_hidden(row.id, state, RESTORING) :
		return "something else is happening to it"
	Scheduler.cancel(guild.id, DELETE_KIND, row.channel_id)
	channel = guild.get_channel(row.channel_id)
	if channel is None :
		StaffModeTransactions().forget_hidden(row.id)
		return None
	_busy.add(row.id)
	try :
		wanted = {Target(o["type"], int(o["id"])) : Override(int(o["allow"]), int(o["deny"])) for o in json.loads(row.overrides)}
		why = await _write(guild, changes_to_match(channel, wanted), run_by, "Brought back a channel that staff mode was deleting")
		if why :
			_failed[row.id] = time.monotonic()
			return why
		StaffModeTransactions().forget_hidden(row.id)
	finally :
		_busy.discard(row.id)
	_failed.pop(row.id, None)
	who = f"<@{run_by}> kept" if run_by else "I kept"
	log(guild, f"{who} {channel.mention} (**{safe_name(channel.name)}**), which staff mode was deleting. It has its permissions "
	           f"back.")
	return None


# == Deleting for real ==

def _keep(guild: discord.Guild, channel: discord.abc.GuildChannel) -> str | None :
	"""Why this channel isn't deleted after all, or None."""
	overrides = Overrides.read(channel)
	bot = Target.of(guild.me)
	if not overrides.get(Target(ROLE, guild.id), Override()).deny & VIEW or any(
			override.allow & VIEW for target, override in overrides.items() if target != bot) :
		return "someone made it visible again"
	if channel in Protected.channels(guild) :
		return "it's protected now"
	if isinstance(channel, discord.CategoryChannel) and channel.channels :
		return "there are channels in it now"
	return None


async def _delete(guild: discord.Guild, row: StaffModePendingDeletes) -> None :
	"""Deletes a channel whose time is up."""
	if not Settings.is_on(guild.id) or Panic.state(guild.id) is not None :
		return  # the next sweep looks again
	channel = guild.get_channel(row.channel_id)
	if why := _keep(guild, channel) :
		log(guild, f"I didn't delete {channel.mention} (**{safe_name(channel.name)}**): {why}.")
		if why.startswith("someone") :  # they gave it new permissions, so those stay
			StaffModeTransactions().forget_hidden(row.id)
		else :
			await _put_back(guild, row, WAITING)
		return
	if ServerSnapshots.before_acting(guild, Snapshots.STAFF_MODE) is None :
		return _postpone(guild, row, WAITING, "I couldn't save a copy of it first")
	if not StaffModeTransactions().move_hidden(row.id, WAITING, DELETING) :
		return  # undone just now
	_busy.add(row.id)
	try :
		await queued(channel.delete(reason=f"Staff mode: hidden by {row.hidden_by} a day ago"))
	except discord.NotFound :
		pass
	except (*DISCORD_ERRORS, TimeoutError) as e :
		logging.warning(f"Staff mode: channel {row.channel_id} in {guild.id} couldn't be deleted: {type(e).__name__}")
		return _postpone(guild, row, DELETING, "Discord didn't let me")
	finally :
		_busy.discard(row.id)
	StaffModeTransactions().forget_hidden(row.id)
	by = f"<@{row.hidden_by}>" if row.hidden_by else "Someone"
	log(guild, f"I deleted the channel **{safe_name(channel.name)}**. {by} asked for that in staff mode, "
	           f"{discord.utils.format_dt(row.hidden_at, 'R')}. `/snapshot restore` can still bring it back.")


def _postpone(guild: discord.Guild, row: StaffModePendingDeletes, state: str, why: str) -> None :
	StaffModeTransactions().postpone_hidden(row.id, state, now() + RETRY)
	log(guild, f"❗ I couldn't delete <#{row.channel_id}>, which staff mode had hidden: {why}. I try again in an hour.")


async def sweep(guild: discord.Guild) -> None :
	"""Deletes what is due, and finishes what a restart interrupted. Runs every minute."""
	for row in StaffModeTransactions().hidden(guild.id) :
		if row.id in _busy :
			continue
		if guild.get_channel(row.channel_id) is None :
			StaffModeTransactions().forget_hidden(row.id)
			Scheduler.cancel(guild.id, DELETE_KIND, row.channel_id)
		elif row.state == RESTORING :
			if time.monotonic() - _failed.get(row.id, -RETRY.total_seconds()) >= RETRY.total_seconds() \
					and not Lockdown.refusal(guild.id, [guild.get_channel(row.channel_id)]) :
				await _put_back(guild, row, RESTORING)
		elif row.state == DELETING :  # the bot stopped halfway, and the channel is still there
			StaffModeTransactions().move_hidden(row.id, DELETING, WAITING)
		elif row.delete_at <= now() :
			await _delete(guild, row)


def register(get_guild) -> None :
	"""Registers the timed deletion. `get_guild` finds a server by its ID."""

	async def due(action: Scheduler.Action) -> None :
		if guild := get_guild(action.guild_id) :  # otherwise the next sweep does it
			spawn(_due(guild), "deleting a hidden channel")

	Scheduler.register(DELETE_KIND, due)


async def _due(guild: discord.Guild) -> None :
	try :
		await sweep(guild)
	except SQLAlchemyError as e :
		logging.error(f"Staff mode: the hidden channels of {guild.id} can't be read: {type(e).__name__}")
