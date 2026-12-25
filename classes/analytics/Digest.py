"""The weekly digest: last week's numbers next to the week before, in a staff channel (section 09, runbook item 09-3).

Staff pick the channel with /digest channel. It is posted every Monday at 09:00 on the server's clock.

Which days. The daily counters are per UTC day, so "last week" is the seven whole UTC days before the moment the digest
is due. For most of the world that is Monday to Sunday. Where it's still Sunday in UTC at that moment (UTC+10 and
further east) it is Sunday to Saturday. So both weeks are always seven complete days, and no day is in two digests or
in none.

Once per Monday. There is one timed action per server, and it remembers `done`: the last Monday (its date on the
server's clock) whose digest was posted or doesn't have to be. The next one is due 7 days after that date.
- When it's due, on_due() books a new try an hour later and puts the posting in the queue. Only when the message is out
  does post() book the next Monday. So a restart, or Discord being down, delays a digest but doesn't lose it.
- After a long time offline only the latest Monday's digest is posted.
- check() books again when the server's time zone changed. `done` stays, so a Monday never gets a second digest. It also
  runs every hour (tasks/AnalyticsTask.py), because the dashboard writes settings without telling this file.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.analytics.Counters import Metric
from classes.automation.common import Refused
from classes.kernel import Modules, Scheduler, ServerTime, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.Scheduler import Action
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import digest_channel_gone
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Refusals import MissingPermissions
from database.transactions.CounterTransactions import CounterTransactions
from resources.configs.ConfigMapping import ConfigMapping

KIND = "weekly_digest"
MONDAY, AT = 0, time(9, 0)
WEEK, DAY = timedelta(days=7), timedelta(days=1)
# When a digest can't be posted, try again every hour for a day.
RETRY, MAX_TRIES = timedelta(hours=1), 24
PERMISSIONS = ["view_channel", "send_messages"]


@dataclass(frozen=True)
class Section :
	"""A part of the digest. It's left out while its module is off, or if there is no such module."""
	title: str
	module: str | None
	lines: tuple[tuple[Metric, str], ...]


SECTIONS = (
	Section("Members", None, ((Metric.JOINS, "Joined"), (Metric.LEAVES, "Left"),
	                          (Metric.EARLY_LEAVES, "Left within 7 days of joining"))),
	Section("Activity", None, ((Metric.MESSAGES, "Messages"),)),
	Section("Forums", Modules.FORUMS, ((Metric.FORUM_POSTS, "New posts"), (Metric.SOLVED_POSTS, "Solved posts"))),
	Section("Tickets", "TICKETS", ((Metric.TICKETS_OPENED, "Opened"), (Metric.TICKETS_CLOSED, "Closed"))),
	Section("Moderation", Modules.MODERATION, ((Metric.CASES, "Cases"),)),
	Section("Automod", Modules.AUTOMOD, ((Metric.AUTOMOD_HITS, "Messages that broke a rule"),)),
	Section("Boosts", Modules.BOOSTS, ((Metric.BOOSTS, "New boosters"),)),
)


# == Settings ==

def channel_id(guild_id: int) -> int | None :
	value = str(ConfigData().get_guild(guild_id).get(ConfigMapping.DIGEST_CHANNEL) or "")
	return int(value) if value.isdecimal() else None


def check_channel(by: discord.Member, channel: discord.TextChannel) -> None :
	"""Refuses a channel where the member's staff group doesn't work, or where the bot can't post."""
	if not StaffScopes.has_scope(by, StaffScopes.MANAGE_ANALYTICS, channel) :
		raise Refused(f"You can't set up the digest in {channel.mention}.")
	if missing := check_missing_channel_permissions(channel, PERMISSIONS) :
		raise MissingPermissions(channel, missing, "post the weekly digest")


def set_channel(guild_id: int, channel: discord.TextChannel | None) -> None :
	"""Picks the channel; None stops the digest."""
	if channel is None :
		ConfigData().remove_key(guild_id, ConfigMapping.DIGEST_CHANNEL)
		Scheduler.cancel(guild_id, KIND)
		return
	ConfigData().add_key(guild_id, ConfigMapping.DIGEST_CHANNEL, channel.id, overwrite=True)
	check(guild_id)


def is_public(channel: discord.abc.GuildChannel) -> bool :
	"""Whether everyone on the server can see the channel."""
	return channel.permissions_for(channel.guild.default_role).view_channel


# == When ==

def _now() -> datetime :
	return datetime.now(timezone.utc)


def _due(guild_id: int, monday: date) -> datetime :
	"""The moment this Monday's digest is due, in UTC."""
	return ServerTime.to_utc(datetime.combine(monday, AT), ServerTime.zone(guild_id))


def last_monday(guild_id: int) -> date :
	"""The latest Monday whose digest is due, or was."""
	upcoming = ServerTime.next_time(guild_id, AT, {MONDAY}, after=_now())
	return upcoming.astimezone(ServerTime.zone(guild_id)).date() - WEEK


def next_due(guild_id: int) -> datetime | None :
	"""When the next digest comes, or None if none is booked."""
	booked = Scheduler.pending(guild_id, KIND)
	return booked[0].run_at if booked else None


def _done(action: Action) -> date :
	return date.fromisoformat(action.details["done"])


def _book(guild_id: int, done: date) -> None :
	"""Books the digest of the Monday after `done`, instead of anything that was booked."""
	Scheduler.cancel(guild_id, KIND)
	Scheduler.schedule(guild_id, KIND, _due(guild_id, done + WEEK), details={"done" : done.isoformat()})


def check(guild_id: int) -> None :
	"""Makes what is booked match the server's channel and time zone. ServerTime.ON_ZONE_CHANGE calls it too."""
	if channel_id(guild_id) is None :
		return  # a digest that is still booked stops by itself
	booked = Scheduler.pending(guild_id, KIND)
	if not booked :
		_book(guild_id, last_monday(guild_id))  # so the first one comes next Monday
		return
	action = booked[-1]
	due = _due(guild_id, _done(action) + WEEK)
	trying = "tries" in action.details and due <= _now()
	if action.run_at != due and not trying :
		_book(guild_id, _done(action))


async def check_all(bot: discord.Client) -> None :
	for guild in list(bot.guilds) :
		try :
			check(guild.id)
		except Exception as e :
			logging.error(f"Could not check the weekly digest of {guild.id}: {e}", exc_info=True)
		await asyncio.sleep(0)


# == Posting ==

async def on_due(bot: discord.Client, action: Action) -> None :
	"""The timed action."""
	guild_id = action.guild_id
	guild, monday = bot.get_guild(guild_id), last_monday(guild_id)
	if guild is None or channel_id(guild_id) is None :  # the bot has left it, or the digest was switched off
		return
	if monday <= _done(action) :
		_book(guild_id, _done(action))
		return
	tries = action.details.get("tries", 0) + 1
	if tries > MAX_TRIES :
		logging.warning(f"The weekly digest of {guild_id} couldn't be posted for a day, waiting for next week")
		_book(guild_id, monday)
		return
	Scheduler.schedule(guild_id, KIND, _now() + RETRY, details={"done" : _done(action).isoformat(), "tries" : tries})
	Queue().add(post(guild, monday), priority=0)


async def post(guild: discord.Guild, monday: date) -> None :
	"""Posts the digest that was due on this Monday, unless that happened already, and books the next."""
	where, booked = channel_id(guild.id), Scheduler.pending(guild.id, KIND)
	if guild.unavailable or where is None or not booked or _done(booked[-1]) >= monday :
		return
	if not Modules.is_enabled(guild.id, Modules.ANALYTICS) :
		_book(guild.id, monday)
		return
	channel = guild.get_channel(where)
	if channel is None :
		set_channel(guild.id, None)
		await _say_channel_gone(guild)
		return
	if missing := check_missing_channel_permissions(channel, PERMISSIONS) :
		if booked[-1].details.get("tries") == 1 :  # not every hour
			await PermissionNotice.notify(guild, channel=channel, missing=missing, purpose="post the weekly digest")
		return
	first, last = week_before(guild.id, monday)
	try :
		await channel.send(build(guild.id, first, last), allowed_mentions=discord.AllowedMentions.none())
	except discord.HTTPException as e :
		logging.warning(f"The weekly digest of {guild.id} couldn't be posted, trying again later: {e.status}")
		return
	_book(guild.id, monday)


async def _say_channel_gone(guild: discord.Guild) -> None :
	"""Tells staff once: the setting is gone after this. In the log, or else the owner by DM; never in a channel that
	members may see."""
	entry = digest_channel_gone(guild.name)
	if LogRouter.post(guild, LogCategory.BOT_SETTINGS, entry) or guild.owner is None :
		return
	try :
		await guild.owner.send(entry.text, allowed_mentions=discord.AllowedMentions.none())
	except discord.HTTPException :
		logging.info(f"Nobody in {guild.id} could be told that the digest stopped")


# == The text ==

def week_before(guild_id: int, monday: date) -> tuple[date, date] :
	"""The first and last day (UTC) in this Monday's digest. See the top of this file."""
	last = _due(guild_id, monday).date() - DAY
	return last - WEEK + DAY, last


def _span(first: date, last: date) -> str :
	return f"{first.day} {first:%B}" + (f" to {last.day} {last:%B}" if last != first else "")


def _change(now: int, before: int) -> str :
	if now == before :
		return "= same"
	share = f" ({abs(now - before) / before:.0%})" if before else ""
	return f"{'↑' if now > before else '↓'} {abs(now - before):,}{share}"


def _lines(guild_id: int, show) -> list[str] :
	"""The sections of the modules that are on, with show(metric) as each number."""
	lines = []
	for section in SECTIONS :
		if section.module and not (section.module in Modules.REGISTRY and Modules.is_enabled(guild_id, section.module)) :
			continue
		lines += [f"**{section.title}**", *(f"- {label}: {show(metric)}" for metric, label in section.lines)]
	return lines


def _can_compare(guild_id: int, first: date) -> bool :
	"""Whether the bot was already counting when the week before began."""
	since = CounterTransactions().first_day(guild_id)
	return since is not None and since <= first - WEEK


def build(guild_id: int, first: date, last: date) -> str :
	"""The digest of these seven days."""
	now, before = (CounterTransactions().totals(guild_id, first - ago, last - ago) for ago in (timedelta(), WEEK))
	compare = _can_compare(guild_id, first)

	def show(metric: Metric) -> str :
		count = now.get(metric, 0)
		return f"**{count:,}**" + (f" {_change(count, before.get(metric, 0))}" if compare else "")

	return "\n".join([
		f"**Weekly digest: {_span(first, last)}**",
		"-# Compared with the week before. Days are in UTC." if compare
		else "-# There is no complete week before this one to compare with yet. Days are in UTC.",
		*_lines(guild_id, show)])


def preview(guild_id: int) -> str :
	"""The numbers of the week that is still going, for /digest preview. An unfinished week always looks worse than a
	whole one, so there are no arrows."""
	first, last = week_before(guild_id, last_monday(guild_id) + WEEK)
	today = min(last, _now().date())
	now = CounterTransactions().totals(guild_id, first, today)
	before = CounterTransactions().totals(guild_id, first - WEEK, first - DAY)
	compare = _can_compare(guild_id, first)

	def show(metric: Metric) -> str :
		return f"**{now.get(metric, 0):,}**" + (f" (the whole week before: {before.get(metric, 0):,})" if compare else "")

	return "\n".join([f"**This week so far: {_span(first, today)}**",
	                  "-# Up to a minute ago. Days are in UTC.", *_lines(guild_id, show)])
