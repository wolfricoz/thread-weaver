"""Protected channels: staff mode can't change or delete them (runbook item 17-6).

Each picked channel gets an override that denies Manage Channels and Manage Permissions to the Staff mode role, through the
permission writer. So Discord itself blocks it, also when the bot is away. A picked category includes every channel in it.

- Nobody gets staff mode while a protected channel lacks its override: ensure().
- sweep() puts back what went missing: a new channel in a protected category, an override that someone removed, a new Staff
  mode role. It only adds. An override only comes off when the owner unpicks the channel.
- A locked channel isn't touched: it goes back to its saved permissions when it opens. The next sweep does it then.
- A protected channel that was deleted and restored has a new ID; it stays protected.
- What someone can do through their other roles is not staff mode's to take away.
"""
import logging
import time

import discord

from classes.permissions import Overrides
from classes.permissions.Overrides import Override, Target, bits, with_inside
from classes.permissions.Writer import Change, ChangeRefused, Outcome, PermissionWriter, change
from classes.safety import Lockdown, ServerSnapshots
from classes.staffmode import Role, Settings
from classes.staffmode.Settings import StaffModeError
from database.transactions.RestoredChannelTransactions import RestoredChannelTransactions

DENIED = bits("manage_channels", "manage_roles")
KIND = "staffmode"
# After a failure: seconds before the sweep tries again. Every try saves a snapshot.
RETRY = 3600

_failed: dict[int, float] = {}


def reset() -> None :
	"""Forgets what is in memory. For tests."""
	_failed.clear()


def picked(guild: discord.Guild) -> list[discord.abc.GuildChannel] :
	"""The channels and categories that the owner picked, as far as they exist."""
	ids = Settings.protected(guild.id)
	if any(guild.get_channel(channel_id) is None for channel_id in ids) :
		restored = RestoredChannelTransactions().for_server(guild.id)
		ids = {ServerSnapshots.now_at(guild, channel_id, restored) or 0 for channel_id in ids}
	return [channel for channel in map(guild.get_channel, sorted(ids)) if channel is not None]


def channels(guild: discord.Guild) -> list[discord.abc.GuildChannel] :
	"""Every protected channel, with those inside a protected category."""
	return with_inside(picked(guild), True)


def _has(channel: discord.abc.GuildChannel, role: discord.Role) -> int :
	"""What the Staff mode role is denied there, of what it should be."""
	return Overrides.read(channel).get(Target.of(role), Override()).deny & DENIED


def missing(guild: discord.Guild) -> list[discord.abc.GuildChannel] :
	"""Protected channels without their override."""
	role = Role.role(guild)
	return [channel for channel in channels(guild) if _has(channel, role) != DENIED] if role else []


def _open(guild: discord.Guild, found: list[discord.abc.GuildChannel]) -> list[discord.abc.GuildChannel] :
	return [channel for channel in found if not Lockdown.refusal(guild.id, [channel])]


async def _write(guild: discord.Guild, changes: list[Change], run_by: int | None, summary: str) -> list[tuple] :
	"""Makes the changes. Returns the channels where that failed, with why. Waits for the queue."""
	try :
		job = PermissionWriter(guild, changes, KIND, run_by, summary).start(skip_blocked=True)
	except ChangeRefused as refused :
		return [(problem.channel, problem.reason) for problem in refused.problems]
	outcome: Outcome = await job.wait()
	return outcome.failed


async def _protect(guild: discord.Guild, found: list[discord.abc.GuildChannel], run_by: int | None) -> list[tuple] :
	target = Target.of(Role.role(guild))
	return await _write(guild, [change(channel, target, Overrides.read(channel).get(target, Override()).merge(deny=DENIED))
	                            for channel in found], run_by, "Protected channels from staff mode")


async def add(guild: discord.Guild, channel: discord.abc.GuildChannel, run_by: int) -> list[tuple] :
	"""Protects a channel that was just picked. Returns where that failed."""
	if Role.role(guild) is None :
		return []  # there is nobody to protect it from yet; switching staff mode on does it
	return await _protect(guild, [found for found in with_inside([channel], True) if _has(found, Role.role(guild)) != DENIED],
	                      run_by)


async def take_off(guild: discord.Guild, channel: discord.abc.GuildChannel, run_by: int) -> list[tuple] :
	"""Takes the override off a channel that was just unpicked, except where it's still protected."""
	role = Role.role(guild)
	if role is None :
		return []
	target, still = Target.of(role), {found.id for found in channels(guild)}
	failed = await _write(guild, [
		change(found, target, Overrides.read(found).get(target, Override()).merge(neutral=DENIED))
		for found in with_inside([channel], True) if found.id not in still and _has(found, role)],
		run_by, "Channels are no longer protected from staff mode")
	# Discord passes a category's change on to its synced channels, also to one that was picked by itself.
	return failed + await _protect(guild, _open(guild, missing(guild)), run_by)


async def ensure(guild: discord.Guild) -> None :
	"""Before someone gets the role: every protected channel must have its override. Raises StaffModeError."""
	left = missing(guild)
	if not left :
		return
	failed = await _protect(guild, _open(guild, left), None)
	if missing(guild) :
		reason = f" ({failed[0][1]})" if failed else ", because it's locked" if not _open(guild, left) else ""
		raise StaffModeError(f"I can't protect {missing(guild)[0].mention} from staff mode{reason}, so nobody gets staff mode. "
		                     f"The server owner can fix that, or use `/staffmode protect` to no longer protect it.")
	_failed.pop(guild.id, None)


async def sweep(guild: discord.Guild) -> None :
	"""Puts back what is missing. Runs every minute."""
	if not Settings.is_on(guild.id) or time.monotonic() - _failed.get(guild.id, -RETRY) < RETRY :
		return
	if left := _open(guild, missing(guild)) :
		if failed := await _protect(guild, left, None) :
			_failed[guild.id] = time.monotonic()
			logging.warning(f"Staff mode: {len(failed)} channels in {guild.id} couldn't be protected")
