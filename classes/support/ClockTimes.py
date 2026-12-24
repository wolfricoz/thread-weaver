"""Clock times and days of the week as people type them: "22:00", "9:30 pm", "mon-fri, sun" (runbook item 13-4).

Days are numbers, 0 for Monday, as in datetime.weekday(). When a time comes round is ServerTime.py's work.
"""
import re
from collections.abc import Collection
from datetime import time

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WORDS = {
	"daily" : range(7), "every day" : range(7), "everyday" : range(7), "all" : range(7),
	"weekdays" : range(5), "weekend" : (5, 6), "weekends" : (5, 6),
}
_TIME = re.compile(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", re.IGNORECASE | re.ASCII)


def parse_time(text: str) -> time | None :
	"""The clock time, or None if it isn't one. 24:00 is midnight."""
	match = _TIME.fullmatch(text.strip())
	if match is None :
		return None
	hour, minute, half = int(match[1]), int(match[2] or 0), (match[3] or "").lower()
	if half :
		if not 1 <= hour <= 12 :
			return None
		hour = hour % 12 + (12 if half == "pm" else 0)
	elif (hour, minute) == (24, 0) :
		hour = 0
	return time(hour, minute) if hour < 24 and minute < 60 else None


def parse_days(text: str) -> frozenset[int] | None :
	"""The days of the week, or None if a part isn't one. A range can go round the weekend: fri-mon."""
	found = set()
	for part in re.split(r"\s*(?:,|\band\b)\s*", text.strip().lower()) :
		if part in WORDS :
			found.update(WORDS[part])
			continue
		first, dash, last = re.sub(r"\s*[-–]\s*", "-", part).partition("-")
		start, end = _day(first), _day(last) if dash else _day(first)
		if start is None or end is None :
			return None
		found.update((start + ahead) % 7 for ahead in range((end - start) % 7 + 1))
	return frozenset(found) or None


def _day(text: str) -> int | None :
	"""A day by its name or the start of it, such as mon or thurs. At least two letters: t is two days."""
	matches = [number for number, name in enumerate(DAYS) if len(text) >= 2 and name.startswith(text.rstrip("."))]
	return matches[0] if len(matches) == 1 else None


def describe_days(days: Collection[int]) -> str :
	chosen = sorted(set(days))
	if len(chosen) == 7 :
		return "every day"
	if chosen == [0, 1, 2, 3, 4] :
		return "Monday to Friday"
	names = [DAYS[day].capitalize() if len(chosen) == 1 else DAYS[day][:3].capitalize() for day in chosen]
	return ", ".join(names)
