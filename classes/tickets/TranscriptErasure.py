"""What /gdpr removal does with ticket transcripts (section 07, item 07-7): servers are warned first, and can keep what they need.

1. A member asks for erasure (classes/gdpr/Removal.py). Nothing goes yet. Every server that has transcripts of their tickets is
   told in its moderation log and its owner by DM, with the ticket numbers and a button to review them.
2. Until the date of the removal, whoever may read a transcript can mark it as needed (decide), with a reason: evidence, a
   dispute or legal claim, or something else in their own words. The evidence of a moderation case that names the ticket
   ("ticket #12") does that by itself; staff can let such a transcript go. A mark to keep it longer (TranscriptMarks.py)
   doesn't: staff see its reason, and still decide.
   A week and a day before the date, the owner gets a reminder if something is still undecided (_remind).
3. On the date, erase() deletes every transcript that has no reason to stay. The rest stays until its normal end.
4. The member gets a DM: what was deleted, what was kept, why and until when. If their DMs are closed, /gdpr data says it.

Everything is on the rows, so a restart changes nothing: check() runs every hour and does what is still to be done. It warns
servers that couldn't be reached before (again after a day), also about tickets that closed since. A server that the bot left
can't be warned, and its transcripts go on the date like any other.

Copies on Discord, in the server's transcript channel or the member's DMs, aren't the bot's and stay where they are.
"""
import io
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

import discord
from sqlalchemy import delete, select, update

from classes.automation.common import Refused
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogEntry, LogRouter
from classes.tickets import TranscriptCrypto, TranscriptSettings
from classes.tickets.TranscriptMarks import numbers as _numbers
from classes.tickets.TranscriptRetention import for_decision, tell_owner
from database.database import Servers, TicketTranscripts as Transcript
from database.transactions.CaseTransactions import CaseTransactions
from database.transactions.GdprTransactions import GdprTransactions
from project.data import BOT_NAME
from views.tickets.ErasureReview import review_button

EVIDENCE, DISPUTE, OTHER, RELEASE, CASE = "evidence", "dispute", "other", "release", "case"
# What the member reads. CASE is never picked: it's what a case that names the ticket does.
REASONS = {
	EVIDENCE : "it's evidence for moderation",
	DISPUTE  : "it's needed for a dispute or a legal claim",
	OTHER    : "the server's staff gave this reason",
	CASE     : "it's evidence in a moderation case",
}
MAX_NOTE = 200
AGAIN_AFTER = timedelta(days=1)
# How many days before the date the owner is reminded, last one first.
REMINDERS = (1, 7)
# Also in modules/Gdpr.py and docs/privacypolicy.md.
PRIVACY_EMAIL = "rico@strykerdevelopment.com"

# When a server's owner was last sent a DM about a member's request: (server, member) -> time.
_tried: dict[tuple[int, int], datetime] = {}


# == Reading ==

def _of(user_id: int) -> list[Transcript] :
	return GdprTransactions().rows(select(Transcript).where(Transcript.opener_id == user_id).order_by(
		Transcript.server_id, Transcript.ticket_number))


def reasons(rows: Iterable[Transcript]) -> dict[int, str | None] :
	"""Why each transcript stays: transcript ID -> one of REASONS, or None if it goes."""
	named, found = {}, {}
	for row in rows :
		if row.decision is None and row.server_id not in named :
			named[row.server_id] = CaseTransactions().tickets_named(row.server_id)
		in_case = row.decision is None and row.ticket_number in named[row.server_id]
		found[row.id] = CASE if in_case else row.decision if row.decision in REASONS else None
	return found


def why(row: Transcript, reason: str) -> str :
	"""The reason, for the member. With OTHER, that's what staff wrote."""
	note = TranscriptCrypto.text_or_none(row.decision_note, row.server_id, row.ticket_number, TranscriptCrypto.DECISION)
	return f"{REASONS[reason]}: {note}" if reason == OTHER and note else REASONS[reason]


# == Warning servers ==

async def asked(bot: discord.Client, user_id: int, until: datetime) -> None :
	"""A member's request runs until this moment: every server with a transcript of theirs is warned, once."""
	if not TranscriptSettings.available() :
		return
	mine = Transcript.opener_id == user_id
	# Kept for a case at an earlier request: whether the case still names the ticket is looked up again.
	GdprTransactions().apply(update(Transcript).where(mine, Transcript.erasure_until.is_(None), Transcript.decision == CASE)
	                         .values(decision=None),
	                         update(Transcript).where(mine, Transcript.erasure_until.is_distinct_from(until)).values(erasure_until=until))
	waiting: dict[int, list[Transcript]] = {}
	for row in _of(user_id) :
		if row.warned_at is None :
			waiting.setdefault(row.server_id, []).append(row)
	for server_id, rows in waiting.items() :
		guild = bot.get_guild(server_id)
		if guild is not None and not guild.unavailable :
			_warn(guild, bot.get_user(user_id) or discord.Object(user_id), rows, until)


def _warn(guild: discord.Guild, user: discord.abc.Snowflake, rows: list[Transcript], until: datetime) -> None :
	text, ids, now = _warning(user, rows, until), [row.id for row in rows], datetime.now(timezone.utc)
	if LogRouter.post(guild, LogCategory.MODERATION, LogEntry(text, view=review_button(guild.id, user.id))) :
		_warned(ids)
	elif now - _tried.get((guild.id, user.id), datetime.min.replace(tzinfo=timezone.utc)) < AGAIN_AFTER :
		return
	_tried[guild.id, user.id] = now
	Queue().add(_warn_owner(guild, text, user.id, ids), priority=1)


async def _warn_owner(guild: discord.Guild, text: str, user_id: int, ids: list[int]) -> None :
	if await tell_owner(guild, text, review_button(guild.id, user_id)) :
		_warned(ids)


def _warned(ids: list[int]) -> None :
	GdprTransactions().apply(update(Transcript).where(Transcript.id.in_(ids), Transcript.warned_at.is_(None)).values(
		warned_at=datetime.now(timezone.utc)))


def _warning(user: discord.abc.Snowflake, rows: list[Transcript], until: datetime) -> str :
	found = reasons(rows)
	stays = [row for row in rows if found[row.id]]
	marked = [row for row in rows if row.marked_days is not None and not found[row.id]]
	kept = f"\nThese stay, because of a case or a reason that staff gave before: {_numbers(stays)}." if stays else ""
	kept += f"\nThese are marked to be kept longer, but that isn't enough now: {_numbers(marked)}." if marked else ""
	return (f"🧹 {entries.who(user)} asked for their data to be deleted. That includes the transcripts of their tickets here: "
	        f"{_numbers(rows)}.{kept}\nThe others are deleted on or shortly after {discord.utils.format_dt(until, 'F')}. If you "
	        f"need one as evidence or for a dispute, choose to keep it before then, with the button or `/ticket transcripts review`. Keep "
	        f"only what you really need: the member is told what stays and why.")


async def check(bot: discord.Client) -> None :
	"""Does what is still to be done for every request that runs. Called every hour."""
	if not TranscriptSettings.available() :
		return
	running = {row.user_id : row.purge_at for row in GdprTransactions().open()}
	# A cancelled request, if it stopped halfway.
	GdprTransactions().apply(_stop(Transcript.opener_id.not_in(list(running))))
	for user_id, until in running.items() :
		await asked(bot, user_id, until)
		_remind(bot, user_id, until)


def _remind(bot: discord.Client, user_id: int, until: datetime) -> None :
	"""Reminds the owners of servers that still have something to decide, a week and a day before the date."""
	left = until - datetime.now(timezone.utc)
	stage = next((days for days in REMINDERS if left <= timedelta(days=days)), None)
	if stage is None :
		return
	servers: dict[int, list[Transcript]] = {}
	for row in _of(user_id) :
		servers.setdefault(row.server_id, []).append(row)
	for server_id, rows in servers.items() :
		found, now = reasons(rows), datetime.now(timezone.utc)
		undecided = [row for row in rows if row.decision is None and not found[row.id] and row.expires_at > now
		             and row.warned_at is not None and row.warned_at < until - timedelta(days=stage)]
		reminded = min((row.reminded_days for row in rows if row.reminded_days is not None), default=None)
		guild = bot.get_guild(server_id)
		if undecided and (reminded is None or reminded > stage) and guild is not None and not guild.unavailable :
			GdprTransactions().apply(update(Transcript).where(Transcript.id.in_([row.id for row in rows])).values(reminded_days=stage))
			Queue().add(_remind_owner(guild, bot.get_user(user_id) or discord.Object(user_id), undecided, until), priority=1)


async def _remind_owner(guild: discord.Guild, user: discord.abc.Snowflake, rows: list[Transcript], until: datetime) -> None :
	text = (f"⏰ The transcripts of these tickets are deleted {discord.utils.format_dt(until, 'R')}, because {entries.who(user)} asked for "
	        f"it: {_numbers(rows)}. Nobody decided about them yet. Need one as evidence or for a dispute? Choose to keep it before "
	        f"{discord.utils.format_dt(until, 'F')}, with the button or `/ticket transcripts review`. Otherwise you don't have to do anything.")
	if not await tell_owner(guild, text, review_button(guild.id, user.id)) :
		LogRouter.post(guild, LogCategory.MODERATION, LogEntry(text, view=review_button(guild.id, user.id)))


def _stop(*which) :
	"""The review ends, and with it what staff decided: a new request gets a new look."""
	return update(Transcript).where(Transcript.erasure_until.is_not(None), *which).values(
		erasure_until=None, warned_at=None, reminded_days=None, decision=None, decision_note=None, decided_by=None)


async def cancelled(bot: discord.Client, user_id: int) -> list[discord.Guild] :
	"""The member keeps their data. Returns the servers that were warned, and should hear this too."""
	servers = {row.server_id for row in _of(user_id) if row.warned_at is not None}
	GdprTransactions().apply(_stop(Transcript.opener_id == user_id))
	for key in [key for key in _tried if key[1] == user_id] :
		del _tried[key]
	return [guild for guild in map(bot.get_guild, servers) if guild is not None]


# == Deciding ==

def under_review(by: discord.Member, user_id: int | None = None) -> list[Transcript] :
	"""The transcripts here that go unless staff keep them, as far as this member may decide about them."""
	which = [Transcript.erasure_until.is_not(None)]
	if user_id is not None :
		which.append(Transcript.opener_id == user_id)
	return for_decision(by, *which)


def decide(by: discord.Member, numbers: Iterable[int], reason: str, note: str | None = None) -> str :
	"""Keeps the transcripts of these tickets, or with RELEASE lets them go. Returns the answer for staff."""
	TranscriptSettings.need_available()
	note = " ".join((note or "").split())
	if reason not in (EVIDENCE, DISPUTE, OTHER, RELEASE) :
		raise Refused("Pick a reason from the list.")
	if reason == OTHER and not note :
		raise Refused("Write why you need to keep it. The member gets to read this.")
	if len(note) > MAX_NOTE :
		raise Refused(f"The reason can have {MAX_NOTE} characters at most.")
	numbers = set(numbers)
	rows = [row for row in under_review(by) if row.ticket_number in numbers]
	if not rows :
		raise Refused("Those transcripts aren't under review any more.")
	changed = GdprTransactions().apply(*(update(Transcript).where(
		Transcript.id == row.id, Transcript.erasure_until.is_not(None)).values(
		decision=reason, decided_by=by.id, decision_note=TranscriptCrypto.seal_text(
			note, row.server_id, row.ticket_number, TranscriptCrypto.DECISION) if reason == OTHER else None) for row in rows))
	if not changed :  # carried out or cancelled a moment ago
		raise Refused("Those transcripts aren't under review any more.")
	what = "doesn't need to keep" if reason == RELEASE else "wants to keep"
	because = "" if reason == RELEASE else f", because {REASONS[reason]}" if reason != OTHER else ", for a reason of their own"
	LogRouter.post(by.guild, LogCategory.MODERATION, LogEntry(
		f"🧹 {by.mention} {what} the transcripts of these tickets when the member's data is deleted: {_numbers(rows)}{because}."))
	return f"{'Not kept' if reason == RELEASE else 'Kept'}: {_numbers(rows)}."


# == The date itself ==

def summary(user_id: int) -> str | None :
	"""What erase() is about to do, for the member. None if they have no transcripts."""
	rows = _of(user_id)
	if not rows :
		return None
	found, names = reasons(rows), {server.id : server.name for server in GdprTransactions().rows(
		select(Servers).where(Servers.id.in_({row.server_id for row in rows})))}
	gone, kept = [], []
	for row in rows :
		name = f"- {names[row.server_id]}, ticket #{row.ticket_number}"
		if reason := found[row.id] :
			kept.append(f"{name}: until {row.expires_at:%Y-%m-%d} at most, because {why(row, reason)}")
		else :
			gone.append(name)
	lines = [f"{BOT_NAME} deleted your data, as you asked. This is what happened to the transcripts of your tickets."]
	if gone :
		lines += ["", "Deleted:", *gone]
	if kept :
		lines += ["", "Kept, because the server needs them:", *kept, "", f"Don't agree? Ask the server's staff, or email "
		          f"{PRIVACY_EMAIL}. You can also complain to the data protection authority of your country."]
	lines += ["", "Copies that a server has on Discord aren't ours: ask the server's staff about them."]
	return "\n".join(lines)


def erase(user_id: int) -> int :
	"""Deletes the transcripts that nobody needs, and writes down why the others stay."""
	found = reasons(_of(user_id))
	gone = [transcript_id for transcript_id, reason in found.items() if not reason]
	by_case = [transcript_id for transcript_id, reason in found.items() if reason == CASE]
	return GdprTransactions().apply(
		delete(Transcript).where(Transcript.id.in_(gone)),
		update(Transcript).where(Transcript.id.in_(by_case)).values(decision=CASE),
		update(Transcript).where(Transcript.opener_id == user_id).values(erasure_until=None, warned_at=None, reminded_days=None),
		update(Transcript).where(Transcript.decided_by == user_id).values(decided_by=None),
		update(Transcript).where(Transcript.marked_by == user_id).values(marked_by=None))


async def tell(bot: discord.Client, user_id: int, text: str) -> None :
	"""The DM after erase()."""
	try :
		user = bot.get_user(user_id) or await bot.fetch_user(user_id)
		message, options = discord.utils.escape_markdown(text), {}
		if len(message) > 2000 :
			message = f"{BOT_NAME} deleted your data, as you asked. The file says what happened to the transcripts of your tickets."
			options["file"] = discord.File(io.BytesIO(text.encode()), "your-transcripts.txt")
		await user.send(message, allowed_mentions=discord.AllowedMentions.none(), **options)
	except discord.HTTPException as e :
		logging.info(f"GDPR: a member couldn't be told about their transcripts: {type(e).__name__}")
