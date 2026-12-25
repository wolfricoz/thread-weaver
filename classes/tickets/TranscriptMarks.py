"""Staff mark transcripts to keep them longer than the server's period, with a reason (premium).

	mark(by, days, reason, number=12)       # one ticket
	mark(by, days, reason, user_id=5)       # everything that is stored now of this member's tickets
	unmark(by, number=12)

A mark keeps a transcript for so many days after the ticket closed, 10 years at most. It only counts while the server has
premium: when that ends, the server's own period counts again, with the notice of TranscriptSettings.apply_period(). It stays
on the transcript, so nothing has to be marked again when premium comes back.

The reason is stored encrypted, and the member can read it with /gdpr data. A mark doesn't stop /gdpr removal: staff see it
there, and still decide themselves (TranscriptErasure.py).
"""
from datetime import datetime, timedelta, timezone

import discord

from classes.automation.common import Refused
from classes.kernel.AccessControl import AccessControl
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.tickets import TranscriptCrypto, TranscriptSettings
from classes.tickets.TranscriptRetention import for_decision
from classes.tickets.TranscriptSettings import describe
from database.database import TicketTranscripts
from database.transactions.TranscriptTransactions import TranscriptTransactions

MAX_REASON = 200
# The choices of the command.
PERIODS = tuple(years * TranscriptSettings.YEAR for years in (1, 2, 3, 5, 7, 10))
MAX_LISTED = 40


def clean_reason(reason: str | None) -> str :
	"""What staff wrote, on one line."""
	reason = " ".join((reason or "").split())
	if not reason :
		raise Refused("Write down why.")
	if len(reason) > MAX_REASON :
		raise Refused(f"The reason can have {MAX_REASON} characters at most.")
	return reason


def reason_of(row: TicketTranscripts) -> str | None :
	"""Why staff marked it; None if they didn't."""
	if row.marked_days is None :
		return None
	return TranscriptCrypto.text_or_none(row.mark_reason, row.server_id, row.ticket_number, TranscriptCrypto.MARK) \
		or "the reason can't be read"


def marked_until(row: TicketTranscripts) -> datetime | None :
	return None if row.marked_days is None else row.created_at + timedelta(days=row.marked_days)


def numbers(rows) -> str :
	"""The ticket numbers, for a message."""
	found = [f"#{row.ticket_number}" for row in rows]
	more = len(found) - MAX_LISTED
	return ", ".join(found[:MAX_LISTED]) + (f" and {more} more" if more > 0 else "")


def _find(by: discord.Member, number: int | None, user_id: int | None) -> list[TicketTranscripts] :
	if (number is None) == (user_id is None) :
		raise Refused("Pick one ticket or one member.")
	which = TicketTranscripts.ticket_number == number if user_id is None else TicketTranscripts.opener_id == user_id
	rows = for_decision(by, which)
	if not rows :
		raise Refused("There is no stored transcript that you can decide about " +
		              (f"of ticket #{number}." if user_id is None else "of this member's tickets."))
	return rows


def _settle(guild_id: int, rows: list[TicketTranscripts]) -> None :
	TranscriptTransactions().settle(
		guild_id, TranscriptSettings.days(guild_id), datetime.now(timezone.utc) + timedelta(days=TranscriptSettings.NOTICE_DAYS),
		marks=AccessControl().is_premium(guild_id), ids=[row.id for row in rows])


def keep(row: TicketTranscripts) -> None :
	"""A ticket closed again and has a new transcript: a mark on the older one counts for it too."""
	if row.marked_days is not None :
		_settle(row.server_id, [row])


def _dates(by: discord.Member, rows: list[TicketTranscripts]) -> str :
	"""Until when these are stored now."""
	ids = [row.id for row in rows]
	shown = [f"- #{row.ticket_number}: until {discord.utils.format_dt(row.expires_at, 'D')}"
	         for row in for_decision(by, TicketTranscripts.id.in_(ids))]
	more = len(shown) - MAX_LISTED
	return "\n".join(shown[:MAX_LISTED] + ([f"- and {more} more"] if more > 0 else []))


def mark(by: discord.Member, period: int, reason: str, number: int | None = None, user_id: int | None = None) -> str :
	"""Keeps these for `period` days after their ticket closed. Returns the answer for staff."""
	TranscriptSettings.need_available()
	guild, reason = by.guild, clean_reason(reason)
	if not AccessControl().is_premium(guild.id) :
		raise Refused(f"Keeping single tickets longer needs premium. Without it, all transcripts are stored for the period that "
		              f"your server picked, {describe(TranscriptSettings.MAX_DAYS)} at most.")
	if not TranscriptSettings.MIN_DAYS <= period <= TranscriptSettings.MARK_DAYS :
		raise Refused(f"A ticket can be kept for {describe(TranscriptSettings.MARK_DAYS)} after it closed at most.")
	found = _find(by, number, user_id)
	server = TranscriptSettings.days(guild.id)
	longer = [row for row in found if period > min(row.days, server)]
	if not longer :
		raise Refused("They are already stored for that long without a mark." if user_id else
		              "It's already stored for that long without a mark.")
	TranscriptTransactions().mark({row.id : TranscriptCrypto.seal_text(reason, guild.id, row.ticket_number, TranscriptCrypto.MARK)
	                               for row in longer}, period, by.id)
	_settle(guild.id, longer)
	LogRouter.post(guild, LogCategory.MODERATION, entries.ticket_setting(
		f"📌 {by.mention} marked the transcripts of these tickets, to keep them until {describe(period)} after they closed: "
		f"{numbers(longer)}."))
	return f"Marked. The member can read your reason with `/gdpr data`.\n{_dates(by, longer)}"


def unmark(by: discord.Member, number: int | None = None, user_id: int | None = None) -> str :
	"""Takes the marks off. What is over its normal time then stays for 30 more days. Returns the answer for staff."""
	TranscriptSettings.need_available()
	marked = [row for row in _find(by, number, user_id) if row.marked_days is not None]
	if not marked :
		raise Refused("Nothing is marked there.")
	TranscriptTransactions().unmark([row.id for row in marked])
	_settle(by.guild.id, marked)
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.ticket_setting(
		f"📌 {by.mention} took the mark off the transcripts of these tickets: {numbers(marked)}."))
	return f"The mark is off.\n{_dates(by, marked)}"
