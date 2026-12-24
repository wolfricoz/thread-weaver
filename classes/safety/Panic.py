"""Panic mode: the whole server read-only and its invites paused, until someone ends it (section 03, item 03-9).

	text = await on(guild, run_by)                     # /panic on
	spawn(on(guild, cause=ANTI_NUKE), "panic mode")    # anti-nuke and raid detection
	text = await off(guild, run_by)                    # /panic off; None if it wasn't on

The locking, saving and restoring is in Lockdown.py. Here: the maximum, the log and the alerts. The owner can set a maximum
number of hours; it's a timed action, so it also ends panic mode after a restart. Without one it ends by hand only.

on() and off() wait until every channel is done, so never await them in a queued task.
"""
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel import Scheduler
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Writer import Progress
from classes.safety import Alerts, Lockdown, Settings
from classes.safety.Background import spawn
from classes.safety.Lockdown import CAUSES, Emergency, PANIC, STAFF
from database.database import Lockdowns
from resources.configs.ConfigMapping import ConfigMapping

END = "panic_end"  # the timed action
MAX_HOURS = 168
# How long to wait when the maximum is reached while Discord has an outage.
RETRY = timedelta(minutes=5)


def state(guild_id: int) -> Lockdowns | None :
	"""Panic mode's row while it's on, or None."""
	return Lockdown.get(guild_id, PANIC)


def maximum(guild_id: int) -> timedelta | None :
	hours = Settings.number(guild_id, ConfigMapping.PANIC_MAX_HOURS, 0)
	return timedelta(hours=hours) if hours else None


def ends_at(guild_id: int) -> datetime | None :
	return next((action.run_at for action in Scheduler.pending(guild_id, END)), None)


async def on(guild: discord.Guild, run_by: int | None = None, cause: str = STAFF,
             progress: Progress | None = None) -> str :
	"""Locks every channel. If it's on already, it locks what isn't locked yet. Returns the report for staff. Raises
	LockdownError if nothing was done."""
	started = await Lockdown.start(guild, PANIC, guild.channels, run_by, cause=cause, summary="Panic mode",
	                               progress=progress)
	_book_end(guild.id)
	text = _report(guild, started)
	LogRouter.post(guild, LogCategory.MODERATION, entries.panic_on(run_by, CAUSES[cause], started.fresh, text))
	if started.fresh or not started.complete :
		who = f" by <@{run_by}>" if run_by else f" {CAUSES[cause]}"
		Alerts.send(guild, f"🚨 **Panic mode was switched on{who}.** {text}\nEnd it with `/panic off`.",
		            owner=run_by != guild.owner_id)
	return text


async def off(guild: discord.Guild, run_by: int | None = None, progress: Progress | None = None) -> str | None :
	"""Puts every channel back as it was. Returns the report for staff, or None if panic mode wasn't on."""
	stopped = await Lockdown.stop(guild, PANIC, run_by, summary="Panic mode ended", progress=progress)
	if stopped is None :
		return None
	Scheduler.cancel(guild.id, END)
	text = stopped.text if stopped.complete else \
		f"{stopped.text}\nNot everything is back yet. Fix the problem, then run `/panic off` again."
	LogRouter.post(guild, LogCategory.MODERATION, entries.panic_off(run_by, text))
	if run_by is None or not stopped.complete :
		Alerts.send(guild, f"🔓 **Panic mode has ended.** {text}")
	return text


def _report(guild: discord.Guild, started: Emergency) -> str :
	lines = [started.text]
	if open_still := Lockdown.still_open(guild) :
		lines.append(f"⚠️ Members can still do this, because I don't have the permission myself: {', '.join(open_still)}.")
	if ends := ends_at(guild.id) :
		lines.append(f"It ends by itself {discord.utils.format_dt(ends, 'R')}.")
	return "\n".join(lines)


# == The maximum ==

def set_maximum(guild_id: int, hours: int) -> None :
	"""Sets the most hours panic mode can last; 0 for no maximum. Also for panic mode that is on now."""
	Settings.save(guild_id, ConfigMapping.PANIC_MAX_HOURS, hours or None)
	Scheduler.cancel(guild_id, END)
	_book_end(guild_id)


def _book_end(guild_id: int) -> None :
	"""Books the end if panic mode is on, there is a maximum, and it isn't booked yet."""
	row, longest = state(guild_id), maximum(guild_id)
	if row is not None and longest is not None and ends_at(guild_id) is None :
		Scheduler.schedule(guild_id, END, row.started_at + longest)


def register(get_guild: Callable[[int], discord.Guild | None]) -> None :
	"""Tells the scheduler how to end panic mode. The cog calls this once."""

	async def ended(action: Scheduler.Action) -> None :
		guild = get_guild(action.guild_id)
		if guild is None or guild.unavailable :
			logging.warning(f"Panic mode in {action.guild_id} should end, but the server isn't available. Trying again later.")
			Scheduler.schedule(action.guild_id, END, datetime.now(timezone.utc) + RETRY)
			return
		spawn(_end_or_retry(guild), "ending panic mode")  # not awaited: this runs in the queue

	Scheduler.register(END, ended)


async def _end_or_retry(guild: discord.Guild) -> None :
	"""The booked end is gone once it ran, so a failure books a new one."""
	try :
		await off(guild)
	except Exception as e :
		logging.error(f"Panic mode in {guild.id} couldn't end, trying again later: {type(e).__name__}")
		Scheduler.schedule(guild.id, END, datetime.now(timezone.utc) + RETRY)


async def resume(guild: discord.Guild) -> None :
	"""After a restart, once Lockdown.resume() is done: panic mode that is on still has its end."""
	_book_end(guild.id)


Lockdown.on_restart(PANIC, lambda guild : on(guild, cause=state(guild.id).cause))
