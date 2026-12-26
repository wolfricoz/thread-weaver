"""The list of transcripts that will expire, for the server's owner: once a month, a month or more before they go.

At the start of a month the owner gets a DM with what goes before the end of next month, and how to keep it. No list if
nothing goes. Only servers that store them for a month or two get less notice. What was on a list isn't on the next one, unless its date changed. If the owner can't be reached, the list
goes to the moderation log. If that fails too, it's tried again the next day.
"""
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogEntry, LogRouter
from classes.permissions.Roles import safe_name
from classes.tickets import TranscriptSettings
from classes.tickets.TranscriptRetention import tell_owner
from database.database import TicketTranscripts
from database.transactions.TranscriptTransactions import TranscriptTransactions

MAX_LISTED = 15
AGAIN_AFTER = timedelta(days=1)

# When the list was last tried, per server. A queue that is slow doesn't get it twice.
_tried: dict[int, datetime] = {}


def _month(now: datetime, further: int = 0) -> datetime :
	"""The start of this month, or of a later one."""
	years, month = divmod(now.month - 1 + further, 12)
	return datetime(now.year + years, month + 1, 1, tzinfo=timezone.utc)


async def check(bot: discord.Client, now: datetime | None = None) -> None :
	"""Sends the lists that are due. Called every hour."""
	if not TranscriptSettings.available() :
		return
	now, rows = now or datetime.now(timezone.utc), TranscriptTransactions()
	before = _month(now, 2)
	for server_id in rows.servers() :
		guild, server = bot.get_guild(server_id), rows.server(server_id)
		if guild is None or guild.unavailable or (server and server.listed_at and server.listed_at >= _month(now)) \
				or now - _tried.get(server_id, now - AGAIN_AFTER) < AGAIN_AFTER :
			continue
		if going := rows.expiring(server_id, before) :
			_tried[server_id] = now
			Queue().add(_tell(guild, going, before), priority=0)


async def _tell(guild: discord.Guild, going: list[TicketTranscripts], before: datetime) -> None :
	text, file = message(going)
	if await tell_owner(guild, text, file=file) or LogRouter.post(guild, LogCategory.MODERATION, LogEntry(text, file=file)) :
		TranscriptTransactions().listed(guild.id, [row.id for row in going], before)


def message(going: list[TicketTranscripts]) -> tuple[str, tuple[str, bytes] | None] :
	"""The list, with a file if it's long. Without the members' names: it can end up in a log."""
	lines = [f"- #{row.ticket_number} {safe_name(row.type_name)}: {discord.utils.format_dt(row.expires_at, 'D')}" for row in going[:MAX_LISTED]]
	file = None
	if len(going) > MAX_LISTED :
		lines.append(f"- and {len(going) - MAX_LISTED} more, in the file")
		file = "transcripts.txt", "\n".join(
			f"#{row.ticket_number} {row.type_name}: {row.expires_at.astimezone(timezone.utc):%Y-%m-%d}" for row in going).encode()
	number = "This ticket transcript is" if len(going) == 1 else f"These {len(going)} ticket transcripts are"
	most = TranscriptSettings.describe(TranscriptSettings.MARK_DAYS)
	return "\n".join([
		f"🗓️ {number} deleted soon, because the time that your server stores them is over:", *lines,
		"Don't need them? Then you don't have to do anything. Otherwise:",
		"- **Download** them on the dashboard.",
		f"- **Mark** the ones you need with `/ticket transcripts mark`, with a reason: up to {most} after the ticket closed (premium).",
		"- **Pick a longer period** with `/ticket transcripts settings`. That never keeps a ticket for longer than its member was "
		"told when they opened it, so it mostly helps for new tickets."]), file
