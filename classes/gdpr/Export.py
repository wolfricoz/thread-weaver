"""The member's copy of their data for /gdpr data, as AgeVerifier does it: a short summary for the message, and
everything in a text file. What is in it comes from classes/gdpr/Registry.py.
"""
from datetime import datetime, timezone

from sqlalchemy import select

from classes.gdpr import Removal
from classes.gdpr.Registry import Section
from classes.gdpr.Sources import day
from database.database import Servers
from database.transactions.GdprTransactions import GdprTransactions
from project.data import BOT_NAME

FAILED = "This could not be read just now. Please try again, or ask us."


def _names(sections: list[Section]) -> dict[int, str] :
	ids = {record.server_id for section in sections for record in section.records if record.server_id}
	return {server.id : server.name for server in GdprTransactions().rows(select(Servers).where(Servers.id.in_(ids)))}


def _lines(section: Section, names: dict[int, str]) -> list[str] :
	if section.failed :
		return [FAILED]
	lines = [f"- {record.text}" + (f" [server: {names.get(record.server_id, 'unknown')} ({record.server_id})]"
	                               if record.server_id else "") for record in section.records]
	return [*lines, f"If you ask for removal: {section.source.on_removal}"] if lines else ["Nothing"]


def build_file(user_id: int, sections: list[Section]) -> str :
	"""Everything stored about the member, as plain text."""
	names = _names(sections)
	lines = [f"{BOT_NAME}: your data", f"Discord user ID: {user_id}", f"Made: {day(datetime.now(timezone.utc))}",
	         "Times are UTC. A \"-\" means: not set."]
	for section in sections :
		lines += ["", f"== {section.source.title} ==", *_lines(section, names)]
	lines += [
		"", "== Not in this file ==",
		"- What servers keep on Discord themselves, such as posts and log channels. Ask the server's staff.",
		f"- {BOT_NAME}'s technical log files, which can contain Discord IDs and are deleted after 7 days.",
		"- Error reports, which can contain the ID of whoever used the command, deleted after 30 days.",
		"- Error notices in our own staff channel, which name the server and whoever used the command, deleted after 90 days.",
	]
	return "\n".join(lines) + "\n"


def build_summary(user_id: int, sections: list[Section]) -> str :
	"""The message that goes with the file."""
	lines = ["**Your data**", f"This is what {BOT_NAME} stores about you. The file has the details."]
	for section in (section for section in sections if section.source.stored) :
		if section.failed :
			lines.append(f"- {section.source.title}: could not be read just now")
		elif section.records :
			lines.append(f"- {section.source.title}: {len(section.records)}")
	if len(lines) == 2 :
		lines[1] = f"{BOT_NAME} stores nothing about you."
	pending = Removal.pending(user_id)
	if pending :
		lines.append(f"\nYour data is due to be deleted on or shortly after {pending}.")
	elif len(lines) > 2 :
		lines.append("\nTo have it deleted, use `/gdpr removal`. It first shows what goes and what stays for a while.")
	live = [section for section in sections if not section.source.stored and (section.records or section.failed)]
	if live :
		lines.append("\nNot stored, but worked out about you when a server's staff look:")
		lines += [f"- {section.source.title}: " + ("could not be read just now" if section.failed else
		                                           f"{len(section.records)} (see the file)") for section in live]
	return "\n".join(lines)
