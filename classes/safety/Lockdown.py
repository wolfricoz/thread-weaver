"""Locks: channels made read-only for a while, and put back exactly as they were (section 03, runbook item 03-9).

Shared by panic mode (Panic.py), raid protection (RaidDetection.py) and channel locks (13-2). Two levels:

	outcome = await lock(guild, LOCK, [channel], run_by, summary="Locked #general")       # channels; a category locks
	outcome = await unlock(guild, LOCK, [channel], run_by, summary="Unlocked #general")   # every channel in it too

	started = await start(guild, PANIC, guild.channels, run_by, cause=STAFF, summary="Panic mode")  # whole server: also
	stopped = await stop(guild, PANIC, run_by, summary="Panic mode ended")                          # pauses the invites

`outcome` is the permission writer's (changed, failed, text). They wait until everything is done, so never await them in
a queued task: use Background.spawn() there.

How a channel comes back exactly:
- Its overrides are saved in lockdown_snapshots before the first write, and only deleted once it's restored. If they
  can't be saved, nothing is locked.
- A saved state is never replaced. Locking again only adds channels that aren't locked yet.
- Reasons overlap: a channel that is locked by panic mode and a raid opens when the last of the two ends.
- Channels that were read-only already are saved too, and after restoring all of them are looked at once more. Both
  because Discord passes a category's change on to the channels in it that happen to look the same.
- A channel that couldn't be restored stays saved; unlocking again tries the rest.
- A channel made in a locked category starts as a copy of it, so locked. It opens with its category (NewChannels.py). When
  another lock is added it gets rows of its own: "following" for the category's reasons, which end with the category's.
- After a restart resume() finishes what was going on: a lock that was halfway is completed, and so is an unlock.
- One thing at a time per server: an unlock waits for the lock before it.

Locking uses the read-only template (14-2), through the permission writer (14-1). Permissions the bot can't change itself
are left out where possible, so it locks what it can; still_open() names them. Administrators can always write.
"""
import asyncio
import logging
import weakref
from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions import Overrides, Templates
from classes.permissions.Overrides import ChannelOverrides, with_inside
from classes.permissions.Writer import ChangeRefused, LOCK as LOCK_KIND, Outcome, PANIC as PANIC_KIND, \
	PermissionWriter, Progress, changes_to_match
from classes.safety import NewChannels
from classes.safety.Background import urgent
from classes.support.PermissionNotice import humanize_permission
from database.database import Lockdowns, LockdownSnapshots
from database.exceptions.CommitError import CommitError
from database.transactions.LockdownTransactions import LockdownTransactions
from project.data import BOT_NAME

# Why a channel is locked (at most 20 characters).
PANIC, RAID, LOCK, SCHEDULE = "panic", "raid", "lock", "schedule"
# What switched on panic mode or raid protection.
STAFF, ANTI_NUKE, RAID_DETECTION = "staff", "anti-nuke", "raid detection"
CAUSES = {STAFF : "by staff", ANTI_NUKE : "by anti-nuke", RAID_DETECTION : "by raid detection"}

STARTING, ON, ENDING = "starting", "on", "ending"
LOCKING, LOCKED, RELEASING = "locking", "locked", "releasing"
FOLLOWING = "following"  # locked only because its category is

# What a locked channel is called, and how to end it, for whoever wants to change its permissions.
NAMES = {
	PANIC : "panic mode is on (`/panic off` ends it)",
	RAID  : "raid protection is on (`/raid end` ends it)",
	LOCK  : "it's locked (`/unlock` opens it)",
	SCHEDULE : "it's locked by a schedule (`/unlock` opens it)",
}
INVITES_DISABLED = "INVITES_DISABLED"
# Seconds to wait for Discord's own events before checking that every channel came back.
SETTLE = 2
SHOWN = 5

_turns: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()

# How to finish switching something on after a restart, per reason.
Starter = Callable[[discord.Guild], Awaitable]
_starters: dict[str, Starter] = {}


class LockdownError(Exception) :
	"""It couldn't be started or ended, and nothing changed. The message is for staff."""


@dataclass
class Emergency :
	"""How switching an emergency on or off went."""
	fresh: bool  # False: it was on already
	outcome: Outcome
	invites: str | None = None  # what's wrong with the invites, if anything

	@property
	def complete(self) -> bool :
		return not self.outcome.failed and self.invites is None

	@property
	def text(self) -> str :
		return self.outcome.text + (f"\n⚠️ {self.invites}" if self.invites else "")


def _turn(guild_id: int) -> asyncio.Lock :
	return _turns.setdefault(guild_id, asyncio.Lock())


# == Asking ==

def get(guild_id: int, reason: str) -> Lockdowns | None :
	"""The server's panic mode or raid protection if it's on, or still ending."""
	return LockdownTransactions().get(guild_id, reason)


def reasons(guild_id: int) -> dict[int, set[str]] :
	"""Why each closed channel is closed. A channel opens when it has no reason left."""
	found: dict[int, set[str]] = {}
	for row in LockdownTransactions().channels(guild_id) :
		found.setdefault(row.channel_id, set()).add(row.reason)
	return found


def open_state(guild: discord.Guild, deleted: Iterable[discord.abc.GuildChannel] = ()) -> dict[int, ChannelOverrides] :
	"""What each locked channel looks like when it's open, for a snapshot that has to outlive the lock. `deleted` are
	channels that are gone already, in case they were made in a locked category."""
	rows = LockdownTransactions().channels(guild.id)
	found = {row.channel_id : NewChannels.load(row.overwrites) for row in rows}
	found |= {channel_id : overrides for channel_id, (overrides, _) in NewChannels.find(guild, rows).items()}
	categories = {category.id : category for category in NewChannels.locked_categories(guild, rows)}
	for channel in deleted :
		category = categories.get(channel.category_id)
		if category and channel.id not in found and (overrides := NewChannels.opened(channel, category)) is not None :
			found[channel.id] = overrides
	return found


def adopt(guild: discord.Guild, channels: Iterable[discord.abc.GuildChannel]) -> None :
	"""Saves which of these channels were made in a locked category, so that they can be opened by themselves. Only right
	before that: what staff change in such a channel until then stays. Raises LockdownError."""
	try :
		_adopt(guild, {channel.id for channel in channels})
	except SQLAlchemyError as e :
		logging.error(f"The new channels of {guild.id} can't be saved: {type(e).__name__}")
		raise LockdownError("I couldn't save the channels' permissions, so nothing was changed.") from None


def _adopt(guild: discord.Guild, channel_ids: Collection[int]) -> None :
	made = NewChannels.find(guild, LockdownTransactions().channels(guild.id))
	_save_made(guild, {channel_id : found for channel_id, found in made.items() if channel_id in channel_ids}, FOLLOWING)


def _save_made(guild: discord.Guild, made: NewChannels.Copies, state: str) -> None :
	if made :
		LockdownTransactions().add(guild.id, {channel_id : (NewChannels.dump(overrides), reasons)
		                                      for channel_id, (overrides, reasons) in made.items()}, state)


def refusal(guild_id: int, channels: Iterable[discord.abc.GuildChannel]) -> str | None :
	"""Why these channels' permissions can't be changed now, or None. A change would open a locked channel, and would be
	lost when the channel is put back."""
	reasons: dict[int, str] = {}
	rows, channels = LockdownTransactions().channels(guild_id), list(channels)
	for row in rows :
		if reasons.get(row.channel_id) != PANIC :
			reasons[row.channel_id] = row.reason
	if rows and channels :
		for channel_id, (_, why) in NewChannels.find(channels[0].guild, rows).items() :
			reasons[channel_id] = PANIC if PANIC in why else min(why)
	locked = [channel for channel in channels if channel.id in reasons]
	if not locked :
		return None
	names = ", ".join(channel.mention for channel in locked[:SHOWN])
	more = f" and {len(locked) - SHOWN} more" if len(locked) > SHOWN else ""
	why = "; ".join(NAMES.get(reason, NAMES[LOCK]) for reason in dict.fromkeys(reasons[channel.id] for channel in locked))
	return (f"🔒 The permissions of {names}{more} can't be changed now: {why}. They are put back exactly as they were when "
	        f"the lock ends, so end it first. Nothing was changed.")


def still_open(guild: discord.Guild) -> list[str] :
	"""What members can keep doing in a locked channel, because the bot lacks the permission itself."""
	held = guild.me.guild_permissions
	if held.administrator :
		return []
	return [humanize_permission(name) for name in Overrides.names_of((Templates.WRITE | Templates.TALK) & ~held.value)]


def problems(guild: discord.Guild, channels: Iterable[discord.abc.GuildChannel]) -> list[tuple] :
	"""Which of these channels, and those in the categories among them, the bot couldn't lock now: (channel, why)."""
	plan = Templates.plan(guild, Templates.READ_ONLY, with_inside(channels, True), fitted=True)
	return [(problem.channel, problem.reason) for problem in PermissionWriter(guild, plan, LOCK_KIND, None, "").problems()]


def _loaded(guild: discord.Guild) -> None :
	"""During an outage the bot has no channels in memory: then every channel would look deleted."""
	if guild.unavailable or guild.me is None :
		raise LockdownError("Discord isn't giving me this server's channels right now, so nothing was changed. Try again "
		                    "in a few minutes.")


# == Channels ==

async def lock(guild: discord.Guild, reason: str, channels: Iterable[discord.abc.GuildChannel], run_by: int | None = None,
               *, summary: str, progress: Progress | None = None, inside: bool = True) -> Outcome :
	"""Makes these channels, and every channel in the categories among them, read-only until unlock(). Raises
	LockdownError if nothing was done because it couldn't be saved. inside=False: only the channels that are named."""
	async with _turn(guild.id) :
		return await _lock(guild, reason, channels, run_by, summary, progress, inside)


async def unlock(guild: discord.Guild, reason: str, channels: Iterable[discord.abc.GuildChannel] | None = None,
                 run_by: int | None = None, *, summary: str, progress: Progress | None = None,
                 inside: bool = True) -> Outcome :
	"""Restores the channels that are locked for this reason: all of them, or these and what's in them. inside=False:
	only the channels that are named; others in a category stay locked. Then anything with an id will do."""
	async with _turn(guild.id) :
		only = None if channels is None else {channel.id for channel in with_inside(channels, inside)}
		return await _unlock(guild, reason, only, run_by, summary, progress)


async def _lock(guild: discord.Guild, reason: str, channels: Iterable[discord.abc.GuildChannel], run_by: int | None,
                summary: str, progress: Progress | None = None, inside: bool = True) -> Outcome :
	_loaded(guild)
	wanted = with_inside(channels, inside)
	writer = PermissionWriter(guild, Templates.plan(guild, Templates.READ_ONLY, wanted, fitted=True), _kind(reason),
	                          run_by, summary)
	blocked = {problem.channel.id for problem in writer.problems()}
	to_change = {channel.id for channel in writer.channels + writer.followers()} - blocked
	# Also the ones that are read-only already: they can change along with their category when that is restored.
	current = {channel.id : NewChannels.dump(Overrides.read(channel)) for channel in wanted + writer.followers()
	           if channel.id not in blocked}
	try :
		_adopt(guild, current)
		added = LockdownTransactions().hold(guild.id, reason, current, to_change, LOCKING, LOCKED)
	except SQLAlchemyError as e :
		logging.error(f"The channels of {guild.id} can't be saved before a lock: {type(e).__name__}")
		raise LockdownError("I couldn't save the channels' permissions, so no channel was locked.") from None
	try :
		outcome = await _write(writer, reason, progress)
	except (CommitError, SQLAlchemyError) :  # before the first write
		LockdownTransactions().remove(guild.id, reason, added)
		raise LockdownError("I couldn't save the channels' permissions, so no channel was locked.") from None
	failed = {channel.id for channel, _ in outcome.failed}
	LockdownTransactions().set_state(guild.id, reason, to_change - failed, LOCKED)
	return outcome


async def _unlock(guild: discord.Guild, reason: str, only: set[int] | None, run_by: int | None, summary: str,
                  progress: Progress | None = None) -> Outcome :
	_loaded(guild)
	total = Outcome(summary, 0)
	rows = LockdownTransactions().channels(guild.id)
	# What the lock did to the categories that open now. Worked out before anything changes: channels made in them open too.
	opening = [category for category in NewChannels.locked_categories(guild, rows)
	           if category.reasons == {reason} and (only is None or category.id in only)]
	made = NewChannels.copies(guild, opening, {row.channel_id for row in rows})
	mine = _to_release(guild, rows, reason, only) | set(made)
	if not mine :
		return total
	_save_made(guild, made, RELEASING)
	LockdownTransactions().set_state(guild.id, reason, mine, RELEASING)
	# Still locked, for another reason or because only some channels open: they are restored later, from the same saved
	# state. Here they only have to stay as they are, also when their category changes.
	held = {row.channel_id for row in rows if row.reason != reason or row.channel_id not in mine}
	saved = {row.channel_id : NewChannels.load(row.overwrites) for row in rows if row.channel_id not in held}
	saved |= {channel_id : Overrides.read(channel) for channel_id in held if (channel := guild.get_channel(channel_id))}
	saved |= {channel_id : overrides for channel_id, (overrides, _) in made.items()}
	for attempt in range(2) :
		if attempt :  # channels made while the others were being opened
			made = NewChannels.copies(guild, opening, saved)
			_save_made(guild, made, RELEASING)
			mine |= set(made)
			saved |= {channel_id : overrides for channel_id, (overrides, _) in made.items()}
		changes = [item for channel_id, before in saved.items() if (channel := guild.get_channel(channel_id))
		           for item in changes_to_match(channel, before)]
		total.failed = []
		if not changes :
			break
		outcome = await _write(PermissionWriter(guild, changes, _kind(reason), run_by, summary), reason, progress)
		total.changed = list(dict.fromkeys(total.changed + outcome.changed))
		total.failed = outcome.failed
		if attempt == 0 :
			await asyncio.sleep(SETTLE)
	left = {channel.id for channel, _ in total.failed}
	total.changed = [channel_id for channel_id in total.changed if channel_id not in left]
	total.total = len(total.changed) + len(left)
	LockdownTransactions().remove(guild.id, reason, mine - left)
	return total


def _to_release(guild: discord.Guild, rows: list[LockdownSnapshots], reason: str, only: set[int] | None) -> set[int] :
	"""The saved channels that this reason lets go of: the ones asked for, and those that only follow their category."""
	mine = [row for row in rows if row.reason == reason]
	if only is None :
		return {row.channel_id for row in mine}
	stays = {row.channel_id for row in mine} - only
	return {row.channel_id for row in mine if row.channel_id in only or row.state == FOLLOWING and (
			(channel := guild.get_channel(row.channel_id)) is None or channel.category_id not in stays)}


async def _write(writer: PermissionWriter, reason: str, progress: Progress | None) -> Outcome :
	"""Carries out the change, as far as the bot can."""
	try :
		job = writer.start(urgent=reason in (PANIC, RAID), skip_blocked=True, progress=progress)
	except ChangeRefused as refused :
		return Outcome(writer.summary, len(writer.plan), failed=[(problem.channel, problem.reason)
		                                                         for problem in refused.problems])
	return await job.wait()


def _kind(reason: str) -> str :
	return PANIC_KIND if reason == PANIC else LOCK_KIND


# == Emergencies: channels and invites, for the whole server ==

async def start(guild: discord.Guild, reason: str, channels: Iterable[discord.abc.GuildChannel],
                run_by: int | None = None, *, cause: str, summary: str, progress: Progress | None = None) -> Emergency :
	"""Locks the channels and pauses invites until stop(). Starting twice locks what isn't locked yet and changes nothing
	that is saved. Raises LockdownError if nothing was done."""
	async with _turn(guild.id) :
		_loaded(guild)
		try :
			fresh = LockdownTransactions().begin(guild.id, reason, cause, STARTING)
		except SQLAlchemyError as e :
			logging.error(f"{reason} can't be saved in {guild.id}: {type(e).__name__}")
			raise LockdownError("I couldn't save that it's on, so nothing was changed.") from None
		invites, outcome = await asyncio.gather(_pause_invites(guild, reason),
		                                        _lock(guild, reason, channels, run_by, summary, progress),
		                                        return_exceptions=True)
		if isinstance(outcome, LockdownError) :  # the invites are paused, so it's on
			invites, outcome = " ".join(filter(None, [str(outcome), _said(invites)])), Outcome(summary, 0)
		for result in (invites, outcome) :
			if isinstance(result, BaseException) :
				raise result
		LockdownTransactions().change(guild.id, reason, state=ON)
		return Emergency(fresh, outcome, invites)


async def stop(guild: discord.Guild, reason: str, run_by: int | None = None, *, summary: str,
               progress: Progress | None = None) -> Emergency | None :
	"""Restores everything start() changed. None if it wasn't on. If something can't be restored, it stays on as "ending"
	and stopping again does the rest."""
	async with _turn(guild.id) :
		_loaded(guild)
		row = LockdownTransactions().get(guild.id, reason)
		if row is None :
			return None
		LockdownTransactions().change(guild.id, reason, state=ENDING)
		invites, outcome = await asyncio.gather(_resume_invites(guild, reason),
		                                        _unlock(guild, reason, None, run_by, summary, progress),
		                                        return_exceptions=True)
		for result in (invites, outcome) :
			if isinstance(result, BaseException) :
				raise result
		stopped = Emergency(True, outcome, invites)
		if stopped.complete :
			LockdownTransactions().end(guild.id, reason)
		return stopped


def _said(invites) -> str | None :
	return invites if isinstance(invites, str) else None


async def _pause_invites(guild: discord.Guild, reason: str) -> str | None :
	"""Pauses the server's invites, unless staff did so already. Returns what's wrong, or None."""
	paused_by_bot = any(row.invites_paused for row in LockdownTransactions().for_server(guild.id))
	if INVITES_DISABLED in guild.features and not paused_by_bot :
		return None  # by staff: then it stays that way when this ends
	if not guild.me.guild_permissions.manage_guild :
		return "The invites aren't paused: I need the **Manage Server** permission for that."
	# Saved first, so they're resumed after a restart too. Resuming invites that aren't paused does nothing.
	LockdownTransactions().change(guild.id, reason, invites_paused=True)
	if INVITES_DISABLED in guild.features :
		return None
	try :
		await urgent(guild.edit(invites_disabled=True, reason=f"{BOT_NAME}: {reason}"))
	except DISCORD_ERRORS as e :
		logging.warning(f"The invites of {guild.id} couldn't be paused: {type(e).__name__}")
		if isinstance(e, discord.Forbidden) :
			LockdownTransactions().change(guild.id, reason, invites_paused=False)
		return "Discord didn't let me pause the invites. Do it in **Server Settings → Invites**."
	return None


async def _resume_invites(guild: discord.Guild, reason: str) -> str | None :
	"""Resumes the invites if this paused them and nothing else needs them paused."""
	rows = {row.reason : row for row in LockdownTransactions().for_server(guild.id)}
	if reason not in rows or not rows[reason].invites_paused :
		return None
	if not any(row.invites_paused for row in rows.values() if row.reason != reason) :
		try :
			# Always asked, whatever the cache says: that can be a moment behind.
			await urgent(guild.edit(invites_disabled=False, reason=f"{BOT_NAME}: {reason} ended"))
		except DISCORD_ERRORS as e :
			logging.warning(f"The invites of {guild.id} couldn't be resumed: {type(e).__name__}")
			return ("The invites are still paused: Discord didn't let me resume them. Check that I have **Manage Server** "
			        "and try again.")
	LockdownTransactions().change(guild.id, reason, invites_paused=False)
	return None


# == After a restart ==

def on_restart(reason: str, starter: Starter) -> None :
	"""Registers how to finish switching on panic mode or raid protection. It must be safe to run twice."""
	_starters[reason] = starter


async def resume(guild: discord.Guild) -> None :
	"""Finishes what a restart interrupted in this server. Does nothing when nothing was."""
	emergencies = {row.reason : row.state for row in LockdownTransactions().for_server(guild.id)}
	for reason, state in emergencies.items() :
		if state == ENDING :
			await stop(guild, reason, summary=f"Finished ending {reason} after a restart")
		elif state == STARTING and reason in _starters :
			await _starters[reason](guild)
	# Scheduled locks work out by themselves what has to be locked now (classes/utility/LockSchedules.py).
	rows = [row for row in LockdownTransactions().channels(guild.id) if row.reason not in (*emergencies, SCHEDULE)]
	for reason in dict.fromkeys(row.reason for row in rows) :
		for state, finish in ((LOCKING, lock), (RELEASING, unlock)) :
			channels = [channel for row in rows if row.reason == reason and row.state == state
			            and (channel := guild.get_channel(row.channel_id))]
			if channels :
				await finish(guild, reason, channels, inside=False,
				             summary=f"Finished {'a lock' if finish is lock else 'an unlock'} after a restart")
