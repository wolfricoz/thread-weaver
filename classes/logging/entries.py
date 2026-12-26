"""What one log entry looks like. LogRouter combines, routes and sends them (classes/logging/LogRouter.py).

LogEntry is the shape; below it is one function per event that builds its text, so every place that logs the
same event looks the same. Add yours here instead of writing the text where the event happens.

An entry is plain text, one to a few lines. Nobody is ever pinged by it, so mentions (<@id>, <#id>) are fine.
Text written by members goes through discord.utils.escape_markdown() first.
"""
from dataclasses import dataclass

import discord

from classes.support import Durations
from data.enums.Cases import CASE_LABELS, SOURCE_LABELS
from resources.configs.ConfigMapping import channels, log_channels, roles

MAX_VALUE = 300


@dataclass(frozen=True)
class LogEntry :
	"""One line or block in a log channel, plus what the ignore lists look at."""
	text: str
	# Where it happened (channel, thread or category) and whose event it is. The ignore lists check these; leave
	# them out for an entry that must be logged whoever did it, such as a setting change.
	channel: discord.abc.GuildChannel | discord.Thread | None = None
	member: discord.Member | discord.User | None = None
	# Name and content of a file to post with it.
	file: tuple[str, bytes] | None = None


def one_line(text) -> str :
	"""Text on one line and cut to a sensible length, so a value can't pose as another log entry."""
	text = " ".join(str(text).split())
	return text if len(text) <= MAX_VALUE else f"{text[:MAX_VALUE]}…"


def setting_change(changes: dict, user_name: str | None) -> LogEntry :
	"""Bot settings that changed: the new value per key, None for a key that was removed. No member is given, so
	the ignore lists never hide a setting change."""
	lines = [f"[CONFIG CHANGE] {one_line(user_name or 'Someone')} changed the configuration:"]
	for key, value in changes.items() :
		shown = "removed" if value is None or value == "" else one_line(value)
		if shown.isdecimal() :
			name = str(key).upper()
			shown = f"<#{shown}>" if name in channels + log_channels else f"<@&{shown}>" if name in roles else shown
		lines.append(f"- `{key}`: {shown}")
	return LogEntry("\n".join([*lines, "-# Turn this log off with `/config toggles`, key `LOG_CONFIG_CHANGES`."]))


# == Cases (classes/moderation/Cases.py). No member is given, so the ignore lists never hide a case. ==

def plain(text, room: int | None = None) -> str :
	"""Text someone typed, on one line and without formatting, so it can't pose as another line of the entry."""
	text = " ".join(str(text).split())
	if room is not None and len(text) > room :
		text = f"{text[:room]}…"
	return discord.utils.escape_markdown(text)


def case_facts(case) -> list[str] :
	"""A case's facts, one per line, for the log and /case view."""
	by = f"<@{case.moderator_id}>" if case.moderator_id else f"{SOURCE_LABELS[case.source]} (automatic)"
	lines = [f"**Member:** <@{case.member_id}> (`{case.member_id}`)", f"**By:** {by}"]
	if case.duration :
		lines.append(f"**Duration:** {Durations.describe(case.duration)}")
	lines.append(f"**Reason:** {plain(case.reason or 'no reason given')}")
	if case.evidence :
		lines.append(f"**Evidence:** {', '.join(plain(line) for line in case.evidence.splitlines() if line.strip())}")
	return lines


def case_opened(case, file: tuple[str, bytes] | None = None) -> LogEntry :
	return LogEntry("\n".join([f"**{CASE_LABELS[case.type]} · case #{case.number}**", *case_facts(case)]), file=file)


def case_edited(case, by: discord.Member, old_reason: str | None, reason: str, evidence: str,
                file: tuple[str, bytes] | None = None) -> LogEntry :
	"""The old and new reason, and what evidence was added; empty for what stayed the same."""
	lines = [f"✏️ {by.mention} changed case #{case.number} (<@{case.member_id}>)."]
	if reason :
		lines += [f"**Old reason:** {plain(old_reason or 'no reason given')}", f"**New reason:** {plain(reason)}"]
	if evidence :
		lines.append(f"**Evidence added:** {plain(evidence)}")
	if file :
		lines.append(f"**File added:** {plain(file[0])}")
	return LogEntry("\n".join(lines), file=file)


def escalation_failed(member_id: int, points: int, action: str, problem: str) -> LogEntry :
	return LogEntry(f"⚠️ <@{member_id}> reached {points} points, but the {action} for that didn't happen: {problem}")


def case_deleted(case, by: discord.Member) -> LogEntry :
	return LogEntry(f"🗑️ {by.mention} deleted case #{case.number} ({CASE_LABELS[case.type]}, <@{case.member_id}>).")
