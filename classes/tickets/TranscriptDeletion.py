"""Staff delete a stored transcript, or only its images, at once.

	await delete(by, 12, "Closed by mistake")
	await delete(by, 12, "ID card in a photo", images_only=True)

- The stored transcript goes first. Then its file in the server's transcript channel goes too, or is replaced by one without
  images (TranscriptPosting.py). If Discord refuses that, staff get a link, to do it by hand.
- What the member got by DM is theirs and stays. So does the ticket's thread.
- A deleted transcript doesn't come back: if the ticket is opened again, it gets no new one. After its images were deleted,
  a new one has no images either.
- Who, when and why is kept for a year (transcript_deletions), the reason encrypted. Nothing from the ticket is in there. It
  stays after /gdpr removal of whoever did it.

This also works for a transcript that can't be read any more, but its images can only be taken out of one that can.
"""
import asyncio

import discord

from classes.automation.common import Refused
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.support import RetentionPolicy
from classes.tickets import TranscriptCrypto, TranscriptPosting, TranscriptSettings
from classes.tickets.TranscriptHtml import without_images
from classes.tickets.TranscriptMarks import clean_reason
from classes.tickets.TranscriptRetention import for_decision
from database.database import TicketTranscripts, TranscriptDeletions
from database.transactions.TranscriptTransactions import TranscriptTransactions

RECORD_DAYS = 365

RetentionPolicy.register("deleted transcripts", RECORD_DAYS, lambda days : TranscriptTransactions().purge_deletions(days))


def reason_of(record: TranscriptDeletions) -> str | None :
	"""Why it was deleted; None if that wasn't saved or can't be read."""
	return TranscriptCrypto.text_or_none(record.reason, record.server_id, record.ticket_number, TranscriptCrypto.DELETION)


async def delete(by: discord.Member, number: int, reason: str, images_only: bool = False) -> str :
	"""Deletes it. Returns the answer for staff. Raises Refused, and then nothing was deleted."""
	TranscriptSettings.need_available()
	guild, reason = by.guild, clean_reason(reason)
	row = next(iter(for_decision(by, TicketTranscripts.ticket_number == number)), None)
	if row is None :
		raise Refused(f"There is no stored transcript of ticket #{number} that you can delete.")
	# A lost key may not stop a deletion, so then there's no reason in the record.
	sealed = None if TranscriptCrypto.problem() else TranscriptCrypto.seal_text(reason, guild.id, number, TranscriptCrypto.DELETION)
	record = {"deleted_by" : by.id, "reason" : sealed}
	stuck = await (_delete_images if images_only else _delete_all)(guild, row, record)
	what = "the images in the transcript" if images_only else "the transcript"
	failed = "\n⚠️ I couldn't do the same with the file in your transcript channel. Delete it by hand:\n" + "\n".join(stuck) \
		if stuck else ""
	LogRouter.post(guild, LogCategory.MODERATION, entries.ticket_setting(
		f"🗑️ {by.mention} deleted {what} of ticket #{number}.{failed}"))
	kept = "" if sealed else " I have no valid key, so your reason isn't saved."
	return f"Deleted {what} of ticket #{number}. If the member got a copy by DM, they still have it.{kept}{failed}"


async def _delete_all(guild: discord.Guild, row: TicketTranscripts, record: dict) -> list[str] :
	posts = TranscriptTransactions().delete(row, **record)
	if posts is None :  # someone else was first
		raise Refused("This transcript was already deleted.")
	return await TranscriptPosting.take_away(guild, posts)


async def _delete_images(guild: discord.Guild, row: TicketTranscripts, record: dict) -> list[str] :
	rows = TranscriptTransactions()
	sealed = rows.html(row.id)
	if sealed is None :
		raise Refused("This transcript was already deleted.")
	html = await asyncio.to_thread(TranscriptCrypto.unpack, sealed, guild.id, row.ticket_number)
	html, images = await asyncio.to_thread(without_images, html)
	if not images :
		raise Refused("There are no images in this transcript.")
	packed = await asyncio.to_thread(TranscriptCrypto.pack, html, guild.id, row.ticket_number)
	if not rows.delete_images(row, packed, TranscriptCrypto.key_id_of(packed), **record) :
		raise Refused("This transcript just changed. Try again.")
	posts = rows.posts(row.id)
	file = await asyncio.to_thread(TranscriptPosting.fit, f"ticket-{row.ticket_number}", html, TranscriptPosting.room_in(guild))
	return await TranscriptPosting.take_away(guild, posts, instead=file)
