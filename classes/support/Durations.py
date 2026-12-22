"""Durations as staff type them ("30m", "1h 30m", "7 days") and as the bot shows them ("1 hour 30 minutes")."""
import re
from datetime import timedelta

_UNITS = {"m" : 60, "h" : 3600, "d" : 86400, "w" : 604800}
_NAMES = {"minute" : 60, "hour" : 3600, "day" : 86400}
_PART = re.compile(r"\s*(\d{1,6})\s*(m|min|mins|minutes?|h|hrs?|hours?|d|days?|w|weeks?)(?![a-z])\s*,?", re.IGNORECASE)


def parse(text: str) -> timedelta | None :
	"""The duration in the text, or None if it isn't one. A number needs a unit: 10 could be minutes or hours."""
	total, position = 0, 0
	while position < len(text) :
		part = _PART.match(text, position)
		if part is None :
			return None
		total += int(part[1]) * _UNITS[part[2][0].lower()]
		position = part.end()
	return timedelta(seconds=total) if total else None


def describe(duration: timedelta | int) -> str :
	"""In words, down to the minute. Takes a timedelta or a number of seconds."""
	left = int(duration.total_seconds() if isinstance(duration, timedelta) else duration)
	parts = []
	for name, size in reversed(_NAMES.items()) :
		count, left = divmod(left, size)
		if count :
			parts.append(f"{count} {name}{'s' if count != 1 else ''}")
	return " ".join(parts) or "less than a minute"
