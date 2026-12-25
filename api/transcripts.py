"""Ticket transcripts for the dashboard (runbook item 07-6): the list, one transcript, and what `/ticket transcripts` does:
switching them on with the terms, the settings, deleting one and marking one. Waits for the GDPR review: until then every
route answers 501, after the usual checks.

Who may read them: members with Manage Server, and the staff role of the ticket's type until 5 years after the ticket closed
(classes/tickets/TranscriptRetention.py). They may also delete and mark them, except their own, which only the owner may.
A transcript that someone may not read gives the same 404 as one that doesn't exist.

A transcript has text that members wrote. It's escaped and has no scripts, but the dashboard must not trust that: show it
with `<iframe sandbox srcdoc="...">`, without `allow-scripts` or `allow-same-origin`, or offer it as a download. Never put it in
the dashboard's own page. The headers here say the same to a browser that opens the answer itself. Don't store or cache it.
"""
import asyncio
import logging
from typing import Annotated

import discord
from fastapi import HTTPException, Query, Response
from pydantic import StrictBool, StrictInt

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, not_found, readable, setup_router, text_id
from classes.automation.common import Refused
from classes.kernel.Modules import TICKETS
from classes.kernel.StaffScopes import MANAGE_TICKETS
from classes.tickets import (TranscriptCrypto, TranscriptDeletion, TranscriptMarks, TranscriptRetention, TranscriptSettings,
                             TranscriptTerms)
from classes.tickets.TranscriptHtml import POLICY
from database.database import TicketTranscripts
from database.transactions.TranscriptTransactions import TranscriptTransactions

router = setup_router()

PAGE = 50
HEADERS = {
	"Content-Security-Policy" : f"sandbox; {POLICY}; frame-ancestors 'none'",
	"X-Content-Type-Options"  : "nosniff",
	"Referrer-Policy"         : "no-referrer",
	"Cache-Control"           : "no-store",
}


class Settings(Body) :
	"""What to change; anything left out stays. A channel of null: transcripts aren't posted."""
	channel_id: Id | None = None
	days: int | None = None
	dm: StrictBool | None = None


class Switch(Body) :
	"""To switch on: also how many days, and the version of the terms that this member read and accepts."""
	on: StrictBool
	days: StrictInt | None = None
	accept_terms: StrictInt | None = None


class Deletion(Body) :
	"""Why, and whether the text stays."""
	reason: str
	images_only: StrictBool = False


class Mark(Body) :
	"""How many days after the ticket closed it has to stay, and why."""
	days: StrictInt
	reason: str


def need_available() -> None :
	if not TranscriptSettings.available() :
		raise HTTPException(status_code=501, detail=TranscriptSettings.NOT_YET)


def transcript_data(row: TicketTranscripts) -> dict :
	return {"number"         : row.ticket_number, "type" : row.type_name, "source" : row.source, "opener_id" : str(row.opener_id),
	        "created_at"     : row.created_at.isoformat(), "expires_at" : row.expires_at.isoformat(), "size" : row.size,
	        "without_images" : row.without_images,
	        # False: its key is gone. It can still be deleted.
	        "readable"       : TranscriptCrypto.can_read(row.key_id),
	        # Only counts with premium: expires_at is what really happens.
	        "mark"           : None if row.marked_days is None else {
		        "until" : TranscriptMarks.marked_until(row).isoformat(), "reason" : TranscriptMarks.reason_of(row),
		        "by_id" : text_id(row.marked_by), "at" : row.marked_at.isoformat()}}


def switch_data(guild: discord.Guild) -> dict :
	on, row = TranscriptSettings.switched_on(guild.id), TranscriptTransactions().server(guild.id)
	if on :
		problem = TranscriptSettings.why_waiting(guild.id)
	else :
		problem = TranscriptCrypto.NO_KEY if TranscriptCrypto.problem() else None
	return {"on"      : on, "days" : TranscriptSettings.days(guild.id) if on else None,
	        "limits"  : {"least"     : TranscriptSettings.MIN_DAYS, "most" : TranscriptSettings.MAX_DAYS,
	                     "suggested" : TranscriptSettings.SUGGESTED_DAYS},
	        "terms"   : {"version"  : TranscriptTerms.VERSION, "text" : TranscriptTerms.TEXT,
	                     "accepted" : None if row is None else {"version" : row.terms_version, "by_id" : str(row.accepted_by),
	                                                            "at"      : row.accepted_at.isoformat()}},
	        # Why nothing is made while it's on, or why it can't be switched on. Null if all is well.
	        "problem" : readable(guild, problem or "") or None}


def settings_data(guild: discord.Guild) -> dict :
	channel = TranscriptSettings.channel_of(guild)
	return {"channel_id" : text_id(channel.id if channel else None), "days" : TranscriptSettings.days(guild.id),
	        "dm"         : TranscriptSettings.sends_copy(guild.id),
	        "limits"     : {"least" : TranscriptSettings.MIN_DAYS, "most" : TranscriptSettings.MAX_DAYS,
	                        "marked" : TranscriptSettings.MARK_DAYS},
	        # Why transcripts can't be posted, if they can't.
	        "problem"    : readable(guild, (channel and TranscriptSettings.channel_problem(channel)) or "") or None}


@router.get("/transcripts/{guildid}")
async def get_transcripts(guildid: int, page: Annotated[int, Query(ge=1, le=100_000)] = 1,
                          by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""The transcripts that this member may read, newest first, 50 on a page. Not what is in them."""
	need_available()
	rows, total = TranscriptRetention.readable_by(by, (page - 1) * PAGE, PAGE)
	return {"transcripts" : [transcript_data(row) for row in rows], "total" : total, "per_page" : PAGE}


@router.get("/transcripts/{guildid}/settings")
async def get_settings(guildid: int, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Where transcripts go, how long they're stored and whether members get a copy."""
	need_available()
	return settings_data(by.guild)


@router.put("/transcripts/{guildid}/settings")
async def change_settings(guildid: int, changes: Settings, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Changes them. `message` says what a shorter period does to the transcripts that exist."""
	need_available()
	channel = channel_of(by.guild, changes.channel_id)
	message = TranscriptSettings.change(by, channel, changes.days, changes.dm,
	                                    no_channel="channel_id" in changes.given() and channel is None)
	return settings_data(by.guild) | {"message" : readable(by.guild, message)}


@router.get("/transcripts/{guildid}/switch")
async def get_switch(guildid: int, by: discord.Member = asks(TICKETS, permission="manage_guild")) :
	"""Whether transcripts are on, and the terms, to show before they are switched on."""
	need_available()
	return switch_data(by.guild)


@router.put("/transcripts/{guildid}/switch")
async def change_switch(guildid: int, wanted: Switch, by: discord.Member = asks(TICKETS, permission="manage_guild")) :
	"""Switches them on or off. Only send accept_terms after this member saw that version and accepted it."""
	need_available()
	message = ""
	if not wanted.on :
		TranscriptSettings.switch_off(by)
	elif wanted.days is None or wanted.accept_terms is None :
		raise Refused("Send days and accept_terms to switch transcripts on.")
	else :
		message = TranscriptSettings.switch_on(by, wanted.days, wanted.accept_terms)
	return switch_data(by.guild) | {"message" : readable(by.guild, message)}


@router.get("/transcripts/{guildid}/deleted")
async def get_deleted(guildid: int, page: Annotated[int, Query(ge=1, le=100_000)] = 1,
                      by: discord.Member = asks(TICKETS, permission="manage_guild")) :
	"""Who deleted a transcript or its images in the past year, when and why; newest first, 50 on a page."""
	need_available()
	rows, total = TranscriptTransactions().deletions(guildid, (page - 1) * PAGE, PAGE)
	return {"deleted" : [{"number" : row.ticket_number, "images_only" : row.images_only, "by_id" : str(row.deleted_by),
	                      "at"     : row.deleted_at.isoformat(), "reason" : TranscriptDeletion.reason_of(row)} for row in rows],
	        "total"   : total, "per_page" : PAGE}


def _real(number: int, what: str = "Transcript") -> int :
	"""A number or ID that can exist."""
	if not 0 < number <= MAX_ID :
		raise not_found(what)
	return number


def _one(by: discord.Member, number: int) -> TicketTranscripts :
	"""The transcript, if this member may read it. If not, it doesn't exist."""
	row = TranscriptTransactions().get(by.guild.id, _real(number))
	if row is None or not TranscriptRetention.may_read(by, row) :
		raise not_found("Transcript")
	return row


@router.put("/transcripts/{guildid}/members/{memberid}/mark")
async def mark_member(guildid: int, memberid: int, wanted: Mark, by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""Marks every stored ticket of a member, also one who left (premium)."""
	need_available()
	answer = TranscriptMarks.mark(by, wanted.days, wanted.reason, user_id=_real(memberid, "Member"))
	return {"message" : readable(by.guild, answer)}


@router.delete("/transcripts/{guildid}/members/{memberid}/mark")
async def unmark_member(guildid: int, memberid: int, by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""Takes the marks off all of them."""
	need_available()
	return {"message" : readable(by.guild, TranscriptMarks.unmark(by, user_id=_real(memberid, "Member")))}


@router.put("/transcripts/{guildid}/{number}/mark")
async def mark_one(guildid: int, number: int, wanted: Mark, by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""Keeps this transcript longer than the server's period (premium)."""
	need_available()
	_one(by, number)
	answer = TranscriptMarks.mark(by, wanted.days, wanted.reason, number=number)
	return transcript_data(_one(by, number)) | {"message" : readable(by.guild, answer)}


@router.delete("/transcripts/{guildid}/{number}/mark")
async def unmark_one(guildid: int, number: int, by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""Takes the mark off."""
	need_available()
	_one(by, number)
	answer = TranscriptMarks.unmark(by, number=number)
	return transcript_data(_one(by, number)) | {"message" : readable(by.guild, answer)}


# Not DELETE: it needs a reason, and not everything passes on the body of a DELETE.
@router.post("/transcripts/{guildid}/{number}/delete")
async def delete_one(guildid: int, number: int, wanted: Deletion, by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""Deletes it at once, or only its images. `message` says what couldn't be deleted on Discord."""
	need_available()
	_one(by, number)
	return {"message" : readable(by.guild, await TranscriptDeletion.delete(by, number, wanted.reason, wanted.images_only))}


@router.get("/transcripts/{guildid}/{number}")
async def get_transcript(guildid: int, number: int,
                         by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""One transcript, as the HTML file itself. The number is that of the ticket. 422 with the reason if it can't be read."""
	need_available()
	row = _one(by, number)
	html = await asyncio.to_thread(_unpacked, row)
	if html is None :  # deleted a moment ago
		raise not_found("Transcript")
	logging.info(f"Transcript {row.id} of {guildid} was read by {by.id}")
	return Response(html, media_type="text/html; charset=utf-8", headers=HEADERS | {
		"Content-Disposition" : f"attachment; filename=\"ticket-{number}.html\""})


def _unpacked(row: TicketTranscripts) -> bytes | None :
	sealed = TranscriptTransactions().html(row.id)
	return None if sealed is None else TranscriptCrypto.unpack(sealed, row.server_id, row.ticket_number)
