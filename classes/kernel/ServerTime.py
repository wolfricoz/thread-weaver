"""The server's time zone, and when a clock time comes round next there (section 13, runbook item 13-3).

The zone is the config key TIMEZONE, an IANA name such as Europe/Amsterdam; UTC when unset. /config timezone sets it,
and so will /setup (11-4). The weekly digest (09-3) and scheduled locks (13-4) ask when to run next:

	ServerTime.next_time(guild.id, time(9, 0), days={0})          # Monday 09:00 on the server's clock, as a UTC time
	Scheduler.schedule(guild.id, "digest", when)                  # book it, and the one after that once it has run

Book one run at a time. Adding 24 hours or 7 days to the last run is an hour off after a daylight saving change.

When the clock changes, a clock time still comes round once on its day:
- A time that doesn't exist (02:30 when 02:00 becomes 03:00) is the moment the clock jumps. So two times in the skipped
  hour, or one in it and one after it, never swap places.
- A time that happens twice (02:30 when 03:00 becomes 02:00) is the first of the two.

A booked time doesn't move when the server picks another zone. A feature that books times adds a function to
ON_ZONE_CHANGE that books them again:

	if rebook not in ServerTime.ON_ZONE_CHANGE :          # in a cog's __init__, which also runs when it's reloaded
		ServerTime.ON_ZONE_CHANGE.append(rebook)          # def rebook(guild_id: int) -> None

Only set_zone() calls them. The dashboard writes its settings straight to the database, so a feature that must follow
that as well checks its bookings now and then too, as the digest does.
"""
import logging
import zoneinfo
from collections.abc import Callable, Collection
from datetime import datetime, time, timedelta, timezone, tzinfo
from functools import cache

from classes.kernel.ConfigData import ConfigData
from resources.configs.ConfigMapping import ConfigMapping

UTC = "UTC"
EVERY_DAY = range(7)
# Called with the server's ID after its zone was saved. Not awaited: a function that has more to do books it. If one
# fails, that is logged and the next one still runs.
ON_ZONE_CHANGE: list[Callable[[int], None]] = []


# == The server's zone ==

@cache
def names() -> tuple[str, ...] :
	"""The zones a server can pick, by name. Only UTC and the Area/City names: short ones such as EST never change
	to summer time, and Etc/GMT+2 means two hours behind UTC."""
	found = [name for name in zoneinfo.available_timezones() if "/" in name and not name.startswith("Etc/")]
	if not found :
		logging.error("No time zone data found, so servers can only use UTC. Install the tzdata package.")
	return UTC, *sorted(found)


def find(text: str) -> str | None :
	"""The zone someone means, in any case: the whole name, or just the city if only one zone has it."""
	wanted = "_".join(text.split()).lower()
	exact = [name for name in names() if name.lower() == wanted]
	matches = exact or [name for name in names() if name.lower().endswith(f"/{wanted}")]
	return matches[0] if len(matches) == 1 else None


def search(text: str, limit: int = 25) -> list[str] :
	"""Zones with this text in their name, for a menu."""
	wanted = "_".join(text.split()).lower()
	return [name for name in names() if wanted in name.lower()][:limit]


def set_zone(guild_id: int, text: str) -> str | None :
	"""Saves the server's zone and returns its name, or None if there is no such zone. The one write path."""
	name = find(text)
	if name is not None :
		ConfigData().add_key(guild_id, ConfigMapping.TIMEZONE, name, overwrite=True)
		for handler in ON_ZONE_CHANGE :
			try :
				handler(guild_id)
			except Exception as e :
				logging.error(f"{getattr(handler, '__name__', handler)} failed after a new time zone in {guild_id}: {e}", exc_info=True)
	return name


def zone_name(guild_id: int) -> str :
	return str(ConfigData().get_key(guild_id, ConfigMapping.TIMEZONE, UTC))


def zone(guild_id: int) -> tzinfo :
	"""The server's zone. UTC if it's unset, or if this machine doesn't know the saved one."""
	name = zone_name(guild_id)
	if name != UTC :
		try :
			return zoneinfo.ZoneInfo(name)
		except (zoneinfo.ZoneInfoNotFoundError, ValueError) :
			logging.warning(f"Unknown time zone {name!r} in {guild_id}; using UTC")
	return timezone.utc


# == Clock times ==

def next_time(guild_id: int, at: time, days: Collection[int] = EVERY_DAY, after: datetime | None = None) -> datetime :
	"""When the server's clock next says `at` on one of these days (0 is Monday), after now or `after`. In UTC."""
	return next_in_zone(zone(guild_id), at, days, after)


def next_in_zone(where: tzinfo, at: time, days: Collection[int] = EVERY_DAY, after: datetime | None = None) -> datetime :
	after = after or datetime.now(timezone.utc)
	if after.tzinfo is None :
		after = after.replace(tzinfo=timezone.utc)
	today = after.astimezone(where).date()
	for ahead in range(8) :  # today's may have passed, and then it's this day next week
		day = today + timedelta(days=ahead)
		if day.weekday() in days :
			moment = to_utc(datetime.combine(day, at.replace(tzinfo=None)), where)
			if moment > after :
				return moment
	raise ValueError(f"No such day of the week: {list(days)}")


def to_utc(local: datetime, where: tzinfo) -> datetime :
	"""The moment a clock in this zone shows `local` (without a tzinfo). See the top of this file for the clock changes."""
	first = local.replace(tzinfo=where, fold=0)
	moment = first.astimezone(timezone.utc)
	if moment.astimezone(where).replace(tzinfo=None, fold=0) == local.replace(fold=0) :
		return moment
	# The clock skips this time. fold 0 and 1 read it with the offset from before and after the jump, which gives a
	# moment on either side of it: close in on the jump itself.
	before = local.replace(tzinfo=where, fold=1).astimezone(timezone.utc).replace(microsecond=0)
	after = moment.replace(microsecond=0) + timedelta(seconds=1)
	while after - before > timedelta(seconds=1) :
		middle = before + timedelta(seconds=(after - before) // timedelta(seconds=2))
		if middle.astimezone(where).utcoffset() == first.utcoffset() :
			before = middle
		else :
			after = middle
	return after
