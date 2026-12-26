"""Transcripts of closed tickets (section 07, item 07-5). Off until the feature is approved: see TranscriptSettings.py.

When a ticket closes, on_closed() starts _make(): it reads the thread, makes one HTML file (TranscriptHtml.py), stores it
encrypted (TranscriptCrypto.py) and sends two copies, to the server's transcript channel and to the member by DM.

- The member's copy of a modmail conversation is made of what the member wrote and what was sent to them, and nothing
  else (_modmail). A message has to be recognised as one of those to get in, so a note that looks odd stays out. The name
  above a reply is the one the member saw. The stored transcript and the one in the channel have everything, with the
  internal notes marked.
- In other tickets the member could read the whole thread, so their copy has all of it, but only if they're still in the
  thread: staff may have taken them out to talk about them. A channel that they can't see keeps its name to itself.
- It doesn't run in the queue: reading a thread and downloading images can take minutes. One transcript at a time, and
  only the two messages that are sent wait in the queue.
- Images are downloaded from Discord and nowhere else (_download). Past a size limit, an image leaves a note.
- Up to 8 MB (compressed and encrypted) is stored. A bigger transcript only goes to the channel and the member.
- After a restart, catch_up() makes what wasn't finished. If a ticket is reopened and closed again, the new transcript
  replaces the stored one, unless staff deleted that: then there is no new one. If they deleted its images, the new one has
  none either (TranscriptDeletion.py).
- Everything stays in memory until it's encrypted: nothing here writes a file.

What was said is never logged. A failure is logged with its kind only.
"""
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import aiohttp
import discord
from discord.utils import DEFAULT_FILE_SIZE_LIMIT_BYTES
from yarl import URL

from classes.kernel.EmbedReplies import split
from classes.kernel.Queue import Queue
from classes.logging import entries as log_entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Roles import safe_name
from classes.safety.Background import spawn
from classes.tickets import Tickets, TranscriptCrypto, TranscriptMarks, TranscriptPosting, TranscriptSettings
from classes.tickets.TranscriptHtml import Block, Entry, File, Page, TOKEN, render, shrink, when
from classes.tickets.TranscriptPosting import MARGIN, MAX_FILE, MB, Named, as_file, fit, room_in
from classes.tickets.common import ThreadGone, find_thread
from database.database import TicketTranscriptTerms, Tickets as Ticket
from database.transactions.TicketTransactions import TicketTransactions
from database.transactions.TranscriptTransactions import TranscriptTransactions

MAX_STORED = 8 * MB
MAX_MESSAGES = 5000
CDN = ("cdn.discordapp.com", "media.discordapp.net")
IMAGE_BYTES, IMAGE_SECONDS, ALL_IMAGES_SECONDS = 10 * MB, 15, 120
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".jfif")
# catch_up() leaves newer ones to on_closed(), and gives up on older ones.
CATCH_UP_AFTER, CATCH_UP_UNTIL = timedelta(minutes=30), timedelta(days=2)

FROM_MEMBER, FROM_STAFF = "Member: ", "Sent to the member by "  # how Modmail.py starts the embeds in the thread

# The tickets whose transcript is being made, and the lock that lets one through at a time, with its event loop.
_busy: set[int] = set()
_gate: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None


def _turn() -> asyncio.Lock :
	"""A lock belongs to the event loop that first waits for it, so a new loop (tests) gets a new one."""
	global _gate
	loop = asyncio.get_running_loop()
	if _gate is None or _gate[0] is not loop :
		_gate = loop, asyncio.Lock()
	return _gate[1]


# == Starting ==

def on_closed(ticket: Ticket, thread: discord.Thread) -> None :
	"""A ticket was closed. Only one whose member was told about the transcript gets one."""
	if TranscriptSettings.is_on(ticket.server_id) and ticket.id not in _busy and TranscriptTransactions().terms(ticket.id) is not None :
		_busy.add(ticket.id)
		spawn(_run(ticket, thread), "a ticket transcript")


async def _run(ticket: Ticket, thread: discord.Thread) -> None :
	try :
		async with _turn() :
			await _make(ticket, thread)
	finally :
		_busy.discard(ticket.id)


async def catch_up(bot: discord.Client) -> int :
	"""Makes the transcripts that a restart or a failure stopped. Called every hour. Returns how many it started."""
	if not TranscriptSettings.available() :
		return 0
	now, started = datetime.now(timezone.utc), 0
	for ticket in TranscriptTransactions().not_made(now - CATCH_UP_UNTIL, now - CATCH_UP_AFTER) :
		guild = bot.get_guild(ticket.server_id)
		if guild is None or ticket.id in _busy or not TranscriptSettings.is_on(guild.id) :
			continue
		try :
			thread = await find_thread(guild, ticket.thread_id)
		except ThreadGone :
			TranscriptTransactions().mark_made(ticket.id)
			continue
		if thread is not None :
			on_closed(ticket, thread)
			started += 1
	return started


# == Making ==

async def _make(ticket: Ticket, thread: discord.Thread) -> None :
	guild, rows = thread.guild, TranscriptTransactions()
	terms, kind = rows.terms(ticket.id), TicketTransactions().type(ticket.type_id)
	if terms is None :
		return
	said = await _read(ticket, thread)
	images = [file for entry in said.everything for file in entry.files if file.is_image]
	bare = rows.has_images(guild.id, ticket.number) is False
	if bare :
		for file in images :
			file.name, file.problem = "Image", "the server's staff deleted the images of this ticket"
	else :
		await _add_images(images)
	member = await _member_who_gets_it(ticket, thread, terms)
	type_name = kind.name if kind else "removed type"
	name = f"ticket-{ticket.number}"

	# Everything that can fail comes first: a second try must not send anything twice.
	room, dm_room = room_in(guild), DEFAULT_FILE_SIZE_LIMIT_BYTES - MARGIN
	html = await asyncio.to_thread(render, _page(guild, ticket, type_name, said.everything, said.cut, None), room)
	file, copy = await asyncio.to_thread(fit, name, html, room), None
	if member is not None :
		mine = await asyncio.to_thread(render, _page(guild, ticket, type_name, said.to_member, said.cut, member), dm_room)
		copy = await asyncio.to_thread(fit, name, mine, dm_room)
	sealed = await asyncio.to_thread(TranscriptCrypto.pack, html, guild.id, ticket.number)
	# All of this can take minutes: staff can have deleted the older transcript or its images, or switched transcripts off.
	# If one is still wanted, catch_up() starts over.
	if rows.terms(ticket.id) is None or not TranscriptSettings.is_on(guild.id) \
			or (rows.has_images(guild.id, ticket.number) is False) != bare :
		return
	stored_until = _store(ticket, type_name, terms, sealed)
	rows.mark_made(ticket.id)
	_to_channel(guild, ticket, type_name, html, file, stored_until)
	if member is not None :
		_send(member, _copy_text(guild, ticket, type_name, copy is not None, stored_until), copy)


def _store(ticket: Ticket, type_name: str, terms: TicketTranscriptTerms, sealed: bytes) -> datetime | None :
	"""Returns until when it's stored, or None if it's too big for that."""
	if len(sealed) > MAX_STORED :
		logging.info(f"The transcript of ticket {ticket.id} isn't stored: {len(sealed)} bytes")
		return None
	rows, days = TranscriptTransactions(), min(terms.days, TranscriptSettings.days(ticket.server_id))
	rows.save(ticket.server_id, ticket.number, source=ticket.source, type_name=type_name, type_id=ticket.type_id,
	          opener_id=ticket.opener_id, html=sealed, key_id=TranscriptCrypto.key_id_of(sealed), size=len(sealed),
	          created_at=ticket.closed_at, days=terms.days, expires_at=ticket.closed_at + timedelta(days=days))
	TranscriptMarks.keep(rows.get(ticket.server_id, ticket.number))
	return rows.get(ticket.server_id, ticket.number).expires_at


def _page(guild: discord.Guild, ticket: Ticket, type_name: str, entries: list[Entry], cut: bool,
          viewer: discord.Member | None) -> Page :
	"""`viewer` is the member, for their own copy. That doesn't say who closed or handled the ticket: they may not know."""
	facts = [("Server", guild.name), ("Opened", when(ticket.opened_at)), ("Closed", when(ticket.closed_at)),
	         ("Reason", ticket.close_reason or "")]
	if viewer is None :
		facts[1 :1] = [("Opened by", f"<@{ticket.opener_id}> ({ticket.opener_id})"),
		               ("Handled by", f"<@{ticket.claimed_by}>" if ticket.claimed_by else "")]
		facts.append(("Closed by", f"<@{ticket.closed_by}>" if ticket.closed_by else "the bot"))
	if cut :
		facts.append(("Note", f"Only the last {MAX_MESSAGES} messages are in here."))
	shown = tuple((name, value) for name, value in facts if value)
	return Page(f"#{ticket.number} {type_name}", shown, tuple(entries), _names(guild, shown, entries, viewer))


def _names(guild: discord.Guild, facts, entries: list[Entry], viewer: discord.Member | None) -> dict[tuple[str, int], str] :
	"""What the mentions show."""
	found = {(match["sign"].replace("!", ""), int(match["id"]))
	         for text in (*(value for _, value in facts), *(text for entry in entries for text in entry.texts()))
	         for match in TOKEN.finditer(text) if match["sign"]}
	names = {}
	for sign, number in found :
		if sign == "@" :
			member = guild.get_member(number)
			names[sign, number] = member.display_name if member else f"unknown user {number}"
		elif sign == "@&" :
			role = guild.get_role(number)
			names[sign, number] = role.name if role else "deleted role"
		else :
			names[sign, number] = _channel_name(guild.get_channel_or_thread(number), viewer)
	return names


def _channel_name(channel, viewer: discord.Member | None) -> str :
	if channel is None :
		return "unknown"
	if viewer is not None :  # what Discord shows them
		private = isinstance(channel, discord.Thread) and channel.is_private()
		if private or not channel.permissions_for(viewer).view_channel :
			return "no access"
	return channel.name


# == Reading the thread ==

@dataclass
class Said :
	"""What was said in a ticket, oldest first: all of it, and what the member saw."""
	everything: list[Entry] = field(default_factory=list, repr=False)
	to_member: list[Entry] = field(default_factory=list, repr=False)
	cut: bool = False


async def _read(ticket: Ticket, thread: discord.Thread) -> Said :
	messages = [message async for message in thread.history(limit=MAX_MESSAGES + 1)]  # newest first
	said = Said(cut=len(messages) > MAX_MESSAGES)
	messages = messages[:MAX_MESSAGES]
	first = None if said.cut or not messages else messages[-1].id
	for message in reversed(messages) :
		entry = _entry(message)
		mine = entry
		if ticket.source == Tickets.MODMAIL :
			entry, mine = _modmail(message, entry, thread.guild, first=message.id == first)
		said.everything.append(entry)
		if mine is not None :
			said.to_member.append(mine)
	return said


def _modmail(message: discord.Message, entry: Entry, guild: discord.Guild, first: bool) -> tuple[Entry, Entry | None] :
	"""The message as staff see it, and as the member saw it: None if they didn't.

	Only the bot's own posts can be something the member saw. An answer to a command or button isn't one."""
	if message.author.id != guild.me.id :
		return _with(entry, label="Internal note, not sent to the member", note=True), None
	text, embeds = split(message)
	embed = embeds[0] if embeds and message.interaction_metadata is None else None
	if embed is None :
		return _with(entry, label="Not sent to the member"), None
	if first and text and embed.title == "Answers" :
		return entry, Entry(entry.at, "You", label="Your answers", blocks=entry.blocks[:1])
	writer = embed.author.name or "" if not text else ""
	if writer.startswith(FROM_MEMBER) :
		shown = Entry(entry.at, writer.removeprefix(FROM_MEMBER), embed.description or "", files=entry.files)
		return _with(shown, label="Member"), shown
	if writer.startswith(FROM_STAFF) :
		footer = embed.footer.text or ""
		# Without the footer it isn't known what the member saw, so the name stays out.
		seen = footer.removeprefix(TranscriptSettings.SEEN_AS) if footer.startswith(TranscriptSettings.SEEN_AS) \
			else f"Staff of {guild.name}"
		files = tuple(Block(title="File", text=value.value or "") for value in embed.fields if value.name == "File")
		return (Entry(entry.at, writer.removeprefix(FROM_STAFF), embed.description or "", files, label=f"Sent to the member as {seen}"),
		        Entry(entry.at, seen, embed.description or "", files, label="Staff"))
	return _with(entry, label="Not sent to the member"), None


def _with(entry: Entry, label: str, note: bool = False) -> Entry :
	return Entry(entry.at, entry.author, entry.text, entry.blocks, entry.files, label, note)


def _entry(message: discord.Message) -> Entry :
	author = message.author
	name = author.name if author.display_name == author.name else f"{author.display_name} ({author.name})"
	if message.is_system() :
		return Entry(message.created_at, name, message.system_content or "", label="Discord")
	blocks = [_block(embed) for embed in split(message)[1]]
	blocks += [Block(title="Forwarded message", text=_lines(snapshot)) for snapshot in message.message_snapshots]
	if message.poll is not None :
		blocks.append(Block(title=f"Poll: {message.poll.question}", text="\n".join(a.text or "" for a in message.poll.answers)))
	labels = ["Bot"] if author.bot else []
	labels += ["edited"] if message.edited_at else []
	return Entry(message.created_at, name, _lines(message), tuple(blocks), tuple(map(_file, message.attachments)),
	             ", ".join(labels))


def _lines(message: discord.Message | discord.MessageSnapshot) -> str :
	"""The text, and the names of stickers. The files of a forwarded message aren't in the thread: only their names."""
	text = message.content if isinstance(message, discord.MessageSnapshot) else split(message)[0]
	lines = [text, *(f"[Sticker: {sticker.name}]" for sticker in message.stickers)]
	if isinstance(message, discord.MessageSnapshot) :
		lines += [f"[File: {attachment.filename}]" for attachment in message.attachments]
	return "\n".join(line for line in lines if line)


def _block(embed: discord.Embed) -> Block :
	return Block(embed.title or "", embed.author.name or "", embed.description or "",
	             tuple((value.name or "", value.value or "") for value in embed.fields), embed.footer.text or "")


def _file(attachment: discord.Attachment) -> File :
	is_image = (attachment.content_type or "").startswith("image/") or attachment.filename.lower().endswith(IMAGES)
	return File(attachment.filename, attachment.size, attachment.url, is_image)


# == Images ==

async def _add_images(files: list[File]) -> None :
	"""Downloads the images and makes them smaller, one by one, until there are too many bytes or it takes too long."""
	kept, until = 0, asyncio.get_running_loop().time() + ALL_IMAGES_SECONDS
	if not files :
		return
	async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=IMAGE_SECONDS)) as session :
		for file in files :
			if file.size > IMAGE_BYTES :
				file.problem = "it's too big"
			elif kept > MAX_FILE or asyncio.get_running_loop().time() > until :
				file.problem = "there are too many images"
			else :
				data = await _download(session, file.url)
				file.picture = await asyncio.to_thread(shrink, data) if data else None
				kept += len(file.picture.data) if file.picture else 0


async def _download(session: aiohttp.ClientSession, address: str) -> bytes | None :
	"""A file from Discord's own servers, or None. The address comes from Discord, but is checked all the same."""
	try :
		url = URL(address)
		if url.scheme != "https" or url.host not in CDN or url.port != 443 or url.user or url.password :
			return None
		async with session.get(url, allow_redirects=False) as response :
			if response.status != 200 :
				return None
			data = bytearray()
			async for chunk in response.content.iter_chunked(64 * 1024) :
				data += chunk
				if len(data) > IMAGE_BYTES :
					return None
			return bytes(data)
	except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e :
		logging.info(f"An image for a transcript could not be downloaded: {type(e).__name__}")
		return None


# == Sending ==

class _Parcel :
	"""The member's copy, for the queue. That logs what fails, and this shows nothing."""

	def __init__(self, target: discord.Member, text: str, file: Named | None) :
		self.target, self.text, self.file = target, text, file

	async def send(self) -> None :
		options = {"file" : as_file(self.file)} if self.file else {}
		try :
			await self.target.send(self.text, allowed_mentions=discord.AllowedMentions.none(), **options)
		except (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError, OSError) as e :
			# Closed DMs. The transcript is stored.
			logging.info(f"A ticket transcript could not be sent to {self.target.id}: {type(e).__name__}")


def _send(member: discord.Member, text: str, file: Named | None) -> None :
	Queue().add(_Parcel(member, text, file).send(), priority=0)


def _to_channel(guild: discord.Guild, ticket: Ticket, type_name: str, html: bytes, file: Named | None,
                stored_until: datetime | None) -> None :
	channel = TranscriptSettings.channel_of(guild)
	if channel is None :
		return
	if problem := TranscriptSettings.channel_problem(channel) :
		logging.info(f"A transcript in {guild.id} isn't posted: its channel is public or closed to the bot")
		LogRouter.post(guild, LogCategory.MODERATION, log_entries.ticket_setting(
			f"⚠️ I didn't post the transcript of ticket #{ticket.number}. {problem}"))
		return
	stored = f"Stored until {discord.utils.format_dt(stored_until, 'D')}." if stored_until else "Too big, so it isn't stored."
	text = (f"📄 Transcript of ticket #{ticket.number}, **{safe_name(type_name)}**, opened by <@{ticket.opener_id}>. {stored}"
	        + ("" if file else " It's also too big to post."))
	Queue().add(TranscriptPosting.ChannelPost(channel, ticket.number, text, html, file, stored_until is not None).send(), priority=0)


def _copy_text(guild: discord.Guild, ticket: Ticket, type_name: str, fits: bool, stored_until: datetime | None) -> str :
	what = "your conversation with the staff of" if ticket.source == Tickets.MODMAIL \
		else f"ticket #{ticket.number}, **{safe_name(type_name)}**, on"
	copy = f"📄 Here is the transcript of {what} **{safe_name(guild.name)}**. Open the file in your browser." if fits \
		else f"📄 The transcript of {what} **{safe_name(guild.name)}** is too big to send you."
	stored = (f"I store it until {discord.utils.format_dt(stored_until, 'D')}. Staff can keep it for up to "
	          f"{TranscriptSettings.describe(TranscriptSettings.MARK_DAYS)}, if they write down why. To ask for deletion, use `/gdpr removal`."
	          if stored_until else "It's too big, so I don't store it.")
	return f"{copy}\n-# {stored}"


async def _member_who_gets_it(ticket: Ticket, thread: discord.Thread, terms: TicketTranscriptTerms) -> discord.Member | None :
	"""The member, if they were told that they get a copy, or the server sends them now, and they can still read the ticket."""
	guild = thread.guild
	if not (terms.dm_copy or TranscriptSettings.sends_copy(guild.id)) :
		return None
	try :
		member = guild.get_member(ticket.opener_id) or await guild.fetch_member(ticket.opener_id)
		if ticket.source != Tickets.MODMAIL :
			if thread.is_private() :
				await thread.fetch_member(member.id)
			elif not thread.permissions_for(member).view_channel :
				return None
		return member
	except discord.HTTPException as e :
		logging.info(f"The member of ticket {ticket.id} gets no transcript: {type(e).__name__}")
		return None


Tickets.AFTER_CLOSE.append(on_closed)
