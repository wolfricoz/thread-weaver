"""Ticket transcripts for the dashboard (runbook item 07-6): the list, one transcript, and the settings of `/ticket transcripts
settings`. Waits for the GDPR review: until then every route answers 501, after the usual checks.

Who may read them: members with Manage Server and the staff role of the ticket's type (classes/tickets/TranscriptRetention.py).
A transcript that someone may not read gives the same 404 as one that doesn't exist.

A transcript has text that members wrote. It's escaped and has no scripts, but the dashboard must not trust that: show it
with `<iframe sandbox srcdoc="...">`, without `allow-scripts` or `allow-same-origin`, or offer it as a download. Never put it in
the dashboard's own page. The headers here say the same to a browser that opens the answer itself. Don't store or cache it.
"""
import asyncio
import logging
import zlib
from typing import Annotated

import discord
from fastapi import HTTPException, Query, Response
from pydantic import StrictBool

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, not_found, readable, setup_router, text_id
from classes.kernel.Modules import TICKETS
from classes.kernel.StaffScopes import MANAGE_TICKETS
from classes.tickets import TranscriptRetention, TranscriptSettings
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


def need_available() -> None :
	if not TranscriptSettings.available() :
		raise HTTPException(status_code=501, detail=TranscriptSettings.NOT_YET)


def transcript_data(row: TicketTranscripts) -> dict :
	return {"number"     : row.ticket_number, "type" : row.type_name, "source" : row.source, "opener_id" : str(row.opener_id),
	        "created_at" : row.created_at.isoformat(), "expires_at" : row.expires_at.isoformat(), "size" : row.size}


def settings_data(guild: discord.Guild) -> dict :
	channel = TranscriptSettings.channel_of(guild)
	return {"channel_id" : text_id(channel.id if channel else None), "days" : TranscriptSettings.days(guild.id),
	        "dm"         : TranscriptSettings.sends_copy(guild.id),
	        "limits"     : {"least" : TranscriptSettings.MIN_DAYS, "most" : TranscriptSettings.most_days(guild.id),
	                        "premium" : TranscriptSettings.PREMIUM_DAYS},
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


@router.get("/transcripts/{guildid}/{number}")
async def get_transcript(guildid: int, number: int,
                         by: discord.Member = asks(TICKETS, allows=TranscriptRetention.may_read_some)) :
	"""One transcript, as the HTML file itself. The number is that of the ticket."""
	need_available()
	row = TranscriptTransactions().get(guildid, number) if 0 < number <= MAX_ID else None
	if row is None or not TranscriptRetention.may_read(by, row) :
		raise not_found("Transcript")
	html = await asyncio.to_thread(_unpacked, row.id)
	if html is None :  # deleted a moment ago
		raise not_found("Transcript")
	logging.info(f"Transcript {row.id} of {guildid} was read by {by.id}")
	return Response(html, media_type="text/html; charset=utf-8", headers=HEADERS | {
		"Content-Disposition" : f"attachment; filename=\"ticket-{number}.html\""})


def _unpacked(transcript_id: int) -> bytes | None :
	packed = TranscriptTransactions().html(transcript_id)
	return None if packed is None else zlib.decompress(packed)
