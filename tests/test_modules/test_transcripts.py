"""Tests for ticket transcripts (classes/tickets/Transcripts.py, TranscriptHtml.py and TranscriptSettings.py, overhaul item
07-5). The server is TicketCase from test_ticket_panels.py. Messages are real discord.py ones, made from what Discord sends.
"""
import asyncio
import io
import secrets
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image
from sqlalchemy import select, update

from classes.automation.common import Refused
from classes.gdpr import Pending
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.safety import Background
from classes.tickets import (Modmail, Tickets, TranscriptCrypto, TranscriptHtml, TranscriptPosting, TranscriptSettings, TranscriptTerms,
                             Transcripts)
from classes.tickets.TranscriptHtml import Entry, File, Page, Picture, render, shrink
from database.database import TicketTranscriptTerms, TicketTranscripts, Tickets as Row
from database.transactions.TranscriptTransactions import TranscriptTransactions
from modules.Tickets import TicketCommands
from resources.configs.ConfigMapping import ConfigMapping, docs
from tests.test_modules.test_docs import read
from tests.test_modules.test_modmail import ModmailCase
from tests.test_modules.test_ticket_panels import (BOT, FORUM, GUILD, HELPER, HELPERS, LOBBY, MEMBER, MEMBER_2, OWNER, STAFF_ROOM,
                                                   SUPPORT, http_error)
from tests.test_modules.test_tickets import LifecycleCase

NOT_YET = "This isn't available yet."
EVIL = "<script>alert(1)</script><img src=https://evil.example/x onerror=alert(1)>\"'><!--"


def picture(size=(20, 10), kind="PNG", **options) -> bytes :
	made = io.BytesIO()
	Image.new("RGB", size, "red").save(made, kind, **options)
	return made.getvalue()


class Safe(HTMLParser) :
	"""Reads a transcript, and fails on anything that could run or load."""
	TAGS = {"html", "head", "meta", "title", "style", "body", "h1", "h2", "h3", "dl", "dt", "dd", "main", "article", "header",
	        "strong", "bdi", "span", "time", "div", "img"}
	ATTRIBUTES = {"lang", "charset", "http-equiv", "content", "name", "class", "dir", "alt", "src"}

	def __init__(self, html: bytes) :
		super().__init__()
		self.images, self.words, self.policy, self.tag = [], [], None, None
		self.feed(html.decode())
		self.text = "".join(self.words)

	def handle_starttag(self, tag, attrs) :
		self.tag = tag
		assert tag in self.TAGS, tag
		assert {name for name, _ in attrs} <= self.ATTRIBUTES, attrs
		attrs = dict(attrs)
		if tag == "img" :
			assert attrs["src"].startswith("data:image/"), attrs["src"][:50]
			self.images.append(attrs["src"])
		if attrs.get("http-equiv") :
			self.policy = attrs["content"]

	def handle_comment(self, data) :
		raise AssertionError("a comment")

	def handle_data(self, data) :
		if self.tag != "style" :
			self.words.append(data)


# Made for this run. A real key is only ever in .env.
KEY = secrets.token_hex(32)


class Approved :
	"""For a test case: the feature is approved and switched on, and nothing is downloaded."""

	def approve(self) :
		pending = patch.object(Pending, "is_pending", return_value=False)
		pending.start()
		self.addCleanup(pending.stop)
		self.download = AsyncMock(return_value=picture())
		loading = patch.object(Transcripts, "_download", self.download)
		loading.start()
		self.addCleanup(loading.stop)
		premium = patch.object(AccessControl(), "premium", [])
		premium.start()
		self.addCleanup(premium.stop)
		self.addCleanup(Transcripts._busy.clear)
		self.keys(KEY)
		# Saved, because changing a setting reads the server's settings again.
		for key, value in (("MODULE_TICKETS", "ENABLED"), (ConfigMapping.TRANSCRIPTS_ENABLED, "ENABLED"), (ConfigMapping.TRANSCRIPT_DAYS, "730")) :
			ConfigData().add_key(GUILD, key, value, overwrite=True)
		TranscriptTransactions().accept(GUILD, TranscriptTerms.VERSION, OWNER)

	def keys(self, key: str, *old: str) -> None :
		"""What is in .env from now on."""
		keys = patch.dict("os.environ", {TranscriptCrypto.KEY : key, TranscriptCrypto.OLD_KEYS : ",".join(old)})
		keys.start()
		self.addCleanup(keys.stop)

	async def finish(self) -> None :
		"""Waits for the transcripts that are being made, and for what they send."""
		await self.drain()
		while Background._tasks :
			await asyncio.gather(*Background._tasks)
		await self.drain()

	def stored(self) -> list[TicketTranscripts] :
		with TranscriptTransactions().createsession() as session :
			return list(session.scalars(select(TicketTranscripts).order_by(TicketTranscripts.id)))

	def html_of(self, row) -> Safe :
		with TranscriptTransactions().createsession() as session :
			sealed = session.scalar(select(TicketTranscripts.html).where(TicketTranscripts.id == row.id))
		return Safe(TranscriptCrypto.unpack(sealed, row.server_id, row.ticket_number))


class TranscriptCase(Approved, LifecycleCase) :

	def setUp(self) :
		super().setUp()
		self.dms, self.closed_dms, self.outside = [], False, set()

		async def dm(user, content=None, **message) :
			if self.closed_dms :
				raise http_error(403, discord.Forbidden)
			self.dms.append((user.id, {"content" : content, **message}))

		async def fetch_member(thread, user_id) :
			if user_id in self.outside :
				raise http_error(404, discord.NotFound)

		self.patch(patch.object(discord.Member, "send", dm))
		self.patch(patch.object(discord.Thread, "fetch_member", fetch_member))

	def message(self, content="", by=MEMBER, embeds=(), files=(), kind=0, **more) :
		number = self.numbers = getattr(self, "numbers", 100) + 1
		user = {"id" : by, "username" : f"user{by}", "discriminator" : "0", "avatar" : None, "bot" : by == BOT}
		return discord.Message(state=self.server.state, channel=more.pop("channel", None) or self.channel(SUPPORT), data={
			"id" : number, "content" : content, "author" : user, "type" : kind, "embeds" : [embed.to_dict() for embed in embeds],
			"attachments" : [{"id" : 1, "filename" : name, "size" : size, "content_type" : None,
			                  "url" : f"https://cdn.discordapp.com/attachments/1/1/{name}", "proxy_url" : ""} for name, size in files],
			"timestamp" : "2026-12-25T10:00:00+00:00", "edited_timestamp" : None, "tts" : False, "mention_everyone" : False,
			"mentions" : [], "mention_roles" : [], "pinned" : False, "flags" : 0, **more})

	def says(self, thread, *messages) :
		"""What is in the thread, oldest first. Discord gives the newest first."""
		self.history[thread.id] = list(reversed(messages))

	async def closed(self, *messages, kind=None, user=MEMBER, reason=None) :
		ticket, thread = await self.open(kind, user)
		self.says(thread, *messages)
		self.sent.clear()
		await Tickets.close(ticket, thread, self.by(HELPER), reason)
		await self.finish()
		return self.rows.get(ticket.id), thread

	def posted(self, channel_id=STAFF_ROOM) -> list[dict] :
		return [message for where, message in self.sent if where == channel_id]

	def set(self, **settings) -> str :
		return TranscriptSettings.change(self.by(), **settings)

	@staticmethod
	def read(file: discord.File) -> bytes :
		file.fp.seek(0)
		return file.fp.read()


class TestSwitchedOff(LifecycleCase) :
	"""Nothing here is patched: this is how the bot runs until the feature is approved."""

	def test_it_waits_for_approval(self) :
		self.assertTrue(Pending.is_pending(TranscriptSettings.FEATURE), "approved? Then delete this class")
		self.assertFalse(TranscriptSettings.available())

	async def test_closing_does_what_it_did(self) :
		for key in (ConfigMapping.TRANSCRIPT_CHANNEL, ConfigMapping.TRANSCRIPT_DM, ConfigMapping.TRANSCRIPT_DAYS) :
			ConfigData().data[str(GUILD)][key] = {ConfigMapping.TRANSCRIPT_CHANNEL : str(STAFF_ROOM)}.get(key, "ENABLED")
		ticket, thread = await self.open()
		with patch.object(discord.Thread, "history") as history, patch.object(Transcripts, "render") as rendered, \
				patch.object(Transcripts, "spawn") as spawn, patch.object(discord.Member, "send") as dm :
			await Tickets.close(ticket, thread, self.by(HELPER), "Done")
			await self.drain()
			self.assertEqual(await Transcripts.catch_up(SimpleNamespace(get_guild=lambda _ : self.guild)), 0)
		for unused in (history, rendered, spawn, dm) :
			unused.assert_not_called()
		self.assertEqual([channel for channel, _ in self.sent], [thread.id, thread.id], "the opening and the closing")
		with self.rows.createsession() as session :
			self.assertEqual(list(session.scalars(select(TicketTranscripts.id))), [])
			self.assertEqual(list(session.scalars(select(TicketTranscriptTerms.ticket_id))), [])

	async def test_nobody_is_told_that_something_is_stored(self) :
		await self.open()
		self.assertIn("I don't store what is written here", self.sent[0][1]["content"])
		self.assertNotIn("transcript", self.sent[0][1]["content"].lower())

	async def test_the_command_says_that_it_isnt_available(self) :
		click = await self.command(TicketCommands, "transcripts_settings")(channel=self.channel(STAFF_ROOM), stored=30)
		self.assertEqual(click.answer, TranscriptSettings.NOT_YET)
		self.assertNotIn(ConfigMapping.TRANSCRIPT_CHANNEL, ConfigData().get_guild(GUILD))

	async def test_a_ticket_from_before_the_approval_never_gets_one(self) :
		"""Its member was told that nothing is stored."""
		ticket, thread = await self.open()
		with patch.object(Pending, "is_pending", return_value=False), patch.object(Transcripts, "spawn") as spawn :
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		spawn.assert_not_called()

	def test_the_docs_agree(self) :
		"""After the approval, the docs may no longer say that it isn't available."""
		pending = Pending.is_pending(TranscriptSettings.FEATURE)
		texts = [docs[key] for key in (ConfigMapping.TRANSCRIPTS_ENABLED, ConfigMapping.TRANSCRIPT_CHANNEL, ConfigMapping.TRANSCRIPT_DAYS, ConfigMapping.TRANSCRIPT_DM)]
		texts += [command.callback.__doc__ for command in TicketCommands.transcripts.commands]
		texts.append(next(line for line in read("docs", "changelog.md").split("\n- ") if line.startswith("**Ticket transcripts.**")))
		for text in texts :
			self.assertEqual(NOT_YET in " ".join(text.split()), pending, text)


class TestMaking(TranscriptCase) :

	def setUp(self) :
		super().setUp()
		self.approve()
		self.set(channel=self.channel(STAFF_ROOM))

	async def test_one_file_that_is_posted_sent_and_stored(self) :
		ticket, _ = await self.closed(self.message("My cat is stuck"), self.message("Which tree?", HELPER, files=[("tree.png", 100)]),
		                              reason="Cat is down")
		posted, = self.posted()
		(user, copy), = self.dms
		row, = self.stored()
		self.assertEqual((user, posted["file"].filename, copy["file"].filename), (MEMBER, "ticket-1.html", "ticket-1.html"))
		self.assertEqual((row.ticket_number, row.type_name, row.opener_id, row.server_id), (1, "Help", MEMBER, GUILD))
		for html in (Safe(self.read(posted["file"])), Safe(self.read(copy["file"])), self.html_of(row)) :
			self.assertIn("My cat is stuck", html.text)
			self.assertIn("Which tree?", html.text)
			self.assertIn("Cat is down", html.text)
			self.assertEqual(len(html.images), 1)
			self.assertIn("default-src 'none'", html.policy)
		self.assertEqual(posted["allowed_mentions"].to_dict(), {"parse" : []})
		self.assertLess(html.text.index("My cat"), html.text.index("Which tree"), "oldest first")
		self.assertNotIn("Closed by", Safe(self.read(copy["file"])).text)

	async def test_stored_as_long_as_the_server_picked(self) :
		self.set(period=90)
		await self.closed(self.message("Hi"))
		row, = self.stored()
		self.assertEqual((row.expires_at - row.created_at, row.days), (timedelta(days=90), 90))

	async def test_never_longer_than_the_member_was_told(self) :
		ticket, thread = await self.open()
		self.assertIn("for at most 2 years", self.sent[0][1]["content"])
		self.set(period=5 * 365)
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		row, = self.stored()
		self.assertEqual(row.expires_at - row.created_at, timedelta(days=730))

	async def test_the_notice(self) :
		self.set(period=365)
		kind = self.type()
		text = Tickets.what_is_kept(self.guild, kind)
		for part in ("for at most 1 year", "copy by DM", "Manage Server", "/gdpr removal", "until 90 days after it closes") :
			self.assertIn(part, text)
		self.assertNotIn("I don't store", text)
		self.set(dm_copy=False)
		self.assertNotIn("DM", Tickets.what_is_kept(self.guild, kind))
		await self.open(kind)
		self.assertLessEqual(len(self.sent[0][1]["content"]), 2000)
		self.assertIn("for at most 1 year", self.sent[0][1]["content"])

	async def test_the_copy_by_dm_can_be_switched_off(self) :
		self.set(dm_copy=False)
		await self.closed(self.message("Hi"))
		self.assertEqual((self.dms, len(self.posted()), len(self.stored())), ([], 1, 1))

	async def test_a_promised_copy_is_still_sent(self) :
		ticket, thread = await self.open()
		self.set(dm_copy=False)
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		self.assertEqual(len(self.dms), 1)

	async def test_closed_dms_dont_stop_the_rest(self) :
		self.closed_dms = True
		await self.closed(self.message("Hi"))
		self.assertEqual((len(self.posted()), len(self.stored())), (1, 1))

	async def test_someone_who_was_taken_out_of_the_thread_gets_no_copy(self) :
		self.outside.add(MEMBER)
		await self.closed(self.message("Now that they're gone", HELPER))
		self.assertEqual((self.dms, len(self.stored())), ([], 1))

	async def test_a_channel_that_everyone_can_see(self) :
		with self.assertRaisesRegex(Refused, "Everyone on the server can see") :
			self.set(channel=self.channel(LOBBY))
		ConfigData().add_key(GUILD, ConfigMapping.TRANSCRIPT_CHANNEL, str(LOBBY), overwrite=True)
		await self.closed(self.message("Hi"))
		self.assertEqual(self.posted(LOBBY), [])
		self.assertIn("I didn't post the transcript of ticket #1", self.logged())
		self.assertEqual(len(self.stored()), 1)

	async def test_without_a_channel_nothing_is_posted(self) :
		self.set(no_channel=True)
		await self.closed(self.message("Hi"))
		self.assertEqual((self.posted(), len(self.stored()), len(self.dms)), ([], 1, 1))

	async def test_too_big_to_store(self) :
		with patch.object(Transcripts, "MAX_STORED", 100) :
			await self.closed(self.message("Hi"))
		self.assertEqual((self.stored(), len(self.posted()), len(self.dms)), ([], 1, 1))
		self.assertIn("isn't stored", self.posted()[0]["content"])
		self.assertIn("I don't store it", self.dms[0][1]["content"])

	async def test_images_that_dont_fit_leave_a_note(self) :
		noise = Image.effect_noise((300, 300), 90)
		made = io.BytesIO()
		noise.save(made, "PNG")
		self.download.return_value = made.getvalue()
		with patch.object(TranscriptPosting, "MAX_FILE", TranscriptPosting.MARGIN + 150_000) :
			ticket, _ = await self.closed(*(self.message(files=[(f"{n}.png", 100)]) for n in range(6)))
		html = self.html_of(self.stored()[0])
		self.assertGreater(len(html.images), 0)
		self.assertLess(len(html.images), 6)
		self.assertEqual(html.text.count("image not included"), 6 - len(html.images))
		self.assertLessEqual(len(self.read(self.posted()[0]["file"])), 150_000)

	async def test_text_that_is_too_big_is_zipped(self) :
		with patch.object(TranscriptPosting, "MAX_FILE", TranscriptPosting.MARGIN + 20_000) :
			await self.closed(*(self.message("word " * 300) for _ in range(30)))
		file = self.posted()[0]["file"]
		self.assertEqual(file.filename, "ticket-1.zip")
		with zipfile.ZipFile(io.BytesIO(self.read(file))) as archive :
			self.assertIn("word word", Safe(archive.read("ticket-1.html")).text)

	async def test_a_very_long_ticket(self) :
		with patch.object(Transcripts, "MAX_MESSAGES", 3) :
			await self.closed(*(self.message(f"number {n}") for n in range(5)))
		text = self.html_of(self.stored()[0]).text
		self.assertNotIn("number 1", text)
		self.assertIn("number 4", text)
		self.assertIn("Only the last 3 messages", text)

	async def test_only_what_discord_hosts_is_included(self) :
		"""An embed's pictures can be on anyone's server."""
		embed = discord.Embed(title="Look", description="here").set_image(url="https://evil.example/x.png").set_thumbnail(
			url="https://evil.example/y.png")
		await self.closed(self.message(embeds=[embed], files=[("notes.txt", 5000)]))
		html = self.html_of(self.stored()[0])
		self.assertNotIn("evil.example", html.text)
		self.assertEqual(html.images, [])
		self.assertIn("notes.txt", html.text)
		self.download.assert_not_called()

	async def test_mentions_have_names(self) :
		await self.closed(self.message(f"<@{HELPER}> and <@&{HELPERS}> in <#{STAFF_ROOM}> <:cat:12345678> <t:0:R> <@777>", HELPER))
		self.assertIn("@user4 and @Helpers in #staff :cat: 1970-01-01 00:00 UTC @unknown user 777", self.html_of(self.stored()[0]).text)
		mine = Safe(self.read(self.dms[0][1]["file"])).text
		self.assertIn("in #no access", mine, "Discord doesn't show the member that channel's name either")
		self.assertNotIn("#staff", mine)

	async def test_a_public_ticket(self) :
		await self.closed(self.message("Hi all"), kind=self.type(channel=FORUM))
		self.assertEqual((len(self.dms), len(self.stored())), (1, 1))

	async def test_closing_again_replaces_it(self) :
		ticket, thread = await self.closed(self.message("First"))
		await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))
		self.says(thread, self.message("First"), self.message("Second"))
		await Tickets.close(self.rows.get(ticket.id), thread, self.by(HELPER), None)
		await self.finish()
		self.assertIn("Second", self.html_of(*self.stored()).text)

	async def test_a_close_that_fails_makes_nothing(self) :
		self.fails["edit_thread"] = http_error(500)
		ticket, thread = await self.open()
		with self.assertRaises(Refused) :
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		self.assertEqual((self.stored(), self.dms), ([], []))

	async def test_what_was_said_isnt_logged(self) :
		with self.assertLogs(level="DEBUG") as logs, patch.object(Transcripts, "render", side_effect=RuntimeError("my secret")) :
			await self.closed(self.message("my secret"))
		self.assertNotIn("my secret", "".join(line for line in logs.output if "Traceback" not in line))
		self.fails["send"] = None
		self.assertEqual(self.stored(), [])

	async def test_a_failed_send_isnt_logged_with_its_text(self) :
		self.closed_dms = True
		with self.assertLogs(level="DEBUG") as logs :
			await self.closed(self.message("my secret"))
		self.assertNotIn("my secret", "\n".join(logs.output))
		self.assertNotIn("Here is the transcript", "\n".join(logs.output))


class TestAfterARestart(TranscriptCase) :

	def setUp(self) :
		super().setUp()
		self.approve()
		self.bot = SimpleNamespace(get_guild=lambda _ : self.guild)

	async def stopped(self, **ago) :
		"""A ticket that closed this long ago, right before the bot stopped."""
		ticket, thread = await self.open()
		self.says(thread, self.message("Hi"))
		with patch.object(Tickets, "AFTER_CLOSE", []) :
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.rows.update(ticket.id, closed_at=datetime.now(timezone.utc) - timedelta(**ago))
		return ticket, thread

	async def test_it_is_made_later(self) :
		await self.stopped(hours=1)
		self.assertEqual(await Transcripts.catch_up(self.bot), 1)
		await self.finish()
		self.assertEqual((len(self.stored()), len(self.dms)), (1, 1))
		self.assertEqual(await Transcripts.catch_up(self.bot), 0, "only once")

	async def test_a_deleted_thread(self) :
		_, thread = await self.stopped(hours=1)
		self.gone(thread)
		self.assertEqual(await Transcripts.catch_up(self.bot), 0)
		self.assertEqual(TranscriptTransactions().not_made(datetime.min.replace(tzinfo=timezone.utc), datetime.now(timezone.utc)), [])

	async def test_not_too_soon_and_not_forever(self) :
		await self.stopped(minutes=1)
		self.assertEqual(await Transcripts.catch_up(self.bot), 0)
		self.rows.update(1, closed_at=datetime.now(timezone.utc) - timedelta(days=3))
		self.assertEqual(await Transcripts.catch_up(self.bot), 0)

	async def test_a_server_the_bot_left(self) :
		await self.stopped(hours=1)
		self.assertEqual(await Transcripts.catch_up(SimpleNamespace(get_guild=lambda _ : None)), 0)


class TestModmail(Approved, ModmailCase) :
	"""The thread has what Modmail.py really posts, so a change there that leaks a note fails here."""

	def setUp(self) :
		super().setUp()
		self.approve()

	message_from = TranscriptCase.message

	def in_thread(self, thread) -> list[discord.Message] :
		"""What the bot posted in the thread, as Discord has it."""
		return [TranscriptCase.message(self, message["content"] or "", BOT, [message["embed"]] if "embed" in message else [])
		        for where, message in self.sent if where == thread.id]

	async def talked(self, *extra, anonymous=None) -> tuple[Safe, Safe] :
		"""A conversation with a reply and notes. Returns the stored transcript and the member's copy."""
		self.on(anonymous=anonymous)
		await self.write("Where is my book?")
		ticket, = self.rows_of()
		thread = self.threads[ticket.thread_id]
		await Tickets.claim_by(ticket.id, self.guild, self.by(HELPER))
		await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "On the shelf")
		said = self.in_thread(thread)
		note = TranscriptCase.message(self, "He always loses it", HELPER)
		self.history[thread.id] = list(reversed([*said, note, *extra]))
		self.dms.clear()
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		copies = [message["file"] for _, message in self.dms if "file" in message]
		self.assertEqual(len(copies), 1)
		return self.html_of(self.stored()[0]), Safe(TranscriptCase.read(copies[0]))

	async def test_notes_never_reach_the_member(self) :
		stored, mine = await self.talked()
		for html in (stored, mine) :
			self.assertIn("Where is my book?", html.text)
			self.assertIn("On the shelf", html.text)
		self.assertIn("He always loses it", stored.text)
		self.assertIn("Internal note, not sent to the member", stored.text)
		for secret in ("loses it", "note", "is handling", "Answer with", "Handled by", "Closed by") :
			self.assertNotIn(secret, mine.text)

	async def test_what_looks_like_a_reply_but_isnt(self) :
		fake = discord.Embed(description="secret").set_author(name="Sent to the member by user4")
		command = {"id" : 1, "type" : 2, "user" : {"id" : 4, "username" : "x", "discriminator" : "0", "avatar" : None},
		           "authorizing_integration_owners" : {}}
		stored, mine = await self.talked(
			TranscriptCase.message(self, "", HELPER, [fake]), TranscriptCase.message(self, "secret", BOT, [fake]),
			TranscriptCase.message(self, "", BOT, [fake], interaction_metadata=command),
			TranscriptCase.message(self, "Member: secret", BOT), TranscriptCase.message(self, "Member: secret", HELPER),
			TranscriptCase.message(self, "", BOT, [discord.Embed(title="Answers", description="secret")]))
		self.assertEqual(stored.text.count("secret"), 7)
		self.assertNotIn("secret", mine.text)

	async def test_the_name_that_the_member_saw(self) :
		stored, mine = await self.talked()
		self.assertIn("user4 · Helpers", mine.text)
		self.assertIn("Sent to the member as user4 · Helpers", stored.text)

	async def test_an_anonymous_reply_stays_anonymous(self) :
		stored, mine = await self.talked(anonymous=True)
		self.assertIn("Staff of Bookclub", mine.text)
		self.assertNotIn("user4", mine.text)
		self.assertIn("user4", stored.text)

	async def test_it_doesnt_matter_what_the_setting_is_later(self) :
		"""Sent anonymously, and then the server switched that off."""
		self.on(anonymous=True)
		await self.write("Hi")
		ticket, = self.rows_of()
		thread = self.threads[ticket.thread_id]
		await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "Hello")
		Modmail.set_up(self.by(), None, None, False)
		self.history[thread.id] = list(reversed(self.in_thread(thread)))
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		mine = Safe(TranscriptCase.read(self.dms[-1][1]["file"]))
		self.assertNotIn("user4", mine.text)

	async def test_a_reply_from_before_the_approval_names_nobody(self) :
		"""It isn't known then who the member saw."""
		old = discord.Embed(description="Old answer").set_author(name="Sent to the member by user4")
		_, mine = await self.talked(TranscriptCase.message(self, "", BOT, [old]))
		self.assertIn("Old answer", mine.text)
		self.assertIn("Staff of Bookclub", mine.text)

	async def test_the_answers_on_the_form(self) :
		self.on()
		member = self.by(MEMBER)
		form = Tickets.answers_embed([("What happened?", True)], ["It broke"])
		await Tickets.open_ticket(member, Modmail.contact_type(GUILD).id, form)
		ticket, = self.rows_of()
		thread = self.threads[ticket.thread_id]
		self.history[thread.id] = list(reversed(self.in_thread(thread)))
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		mine = Safe(TranscriptCase.read(self.dms[-1][1]["file"])).text
		self.assertIn("It broke", mine)
		self.assertNotIn("internal note", mine)


class TestFile(unittest.TestCase) :

	def page(self, *entries, **more) -> Page :
		return Page(more.get("title", "#1 Help"), (("Reason", more.get("reason", "")),), entries, more.get("names", {}))

	def test_nothing_that_members_write_works_as_html(self) :
		block = TranscriptHtml.Block(EVIL, EVIL, EVIL, ((EVIL, EVIL),), EVIL)
		file = File(EVIL, 10, is_image=True, problem=EVIL)
		shown = File(EVIL, 10, is_image=True, picture=Picture("image/webp", b"x"))
		entry = Entry(datetime.now(timezone.utc), EVIL, EVIL + f"<@5> <:a:1> </{'x' * 9}\":5>", (block,), (file, shown), EVIL)
		html = render(self.page(entry, title=EVIL, reason=EVIL, names={("@", 5) : EVIL}), 10 ** 6)
		safe = Safe(html)
		self.assertEqual(len(safe.images), 1)
		self.assertGreater(safe.text.count("<script>alert(1)</script>"), 10, "it's there, as text")
		self.assertNotIn(b"<script", html)
		self.assertNotIn(b"<img src=h", html)

	def test_the_policy_allows_its_own_style_and_nothing_else(self) :
		self.assertEqual(TranscriptHtml.POLICY.split("; ")[0], "default-src 'none'")
		self.assertNotIn("unsafe", TranscriptHtml.POLICY)
		self.assertNotIn("http", TranscriptHtml.POLICY)
		self.assertNotIn(b"url(", render(self.page(), 1000))
		self.assertNotIn(b"@import", render(self.page(), 1000))

	def test_characters_that_no_file_can_have(self) :
		text = Safe(render(self.page(Entry(datetime.now(timezone.utc), "a\x00b", "x\ud800y\x1bz\nnew <t:99999999999999> <t:9999999999999>")), 1000)).text
		self.assertIn("ab", text)
		self.assertIn("xyz\nnew", text)

	def test_images_are_made_again(self) :
		exif = Image.Exif()
		exif[0x010e] = "home address"
		data = picture((3000, 100), "JPEG", exif=exif)
		self.assertIn(b"home address", data)
		made = shrink(data)
		self.assertEqual(made.kind, "image/webp")
		self.assertNotIn(b"home address", made.data)
		with Image.open(io.BytesIO(made.data)) as image :
			self.assertEqual(image.size[0], TranscriptHtml.MAX_IMAGE_DIM)

	def test_what_isnt_an_image(self) :
		for data in (b"", b"<svg onload='alert(1)'/>", b"<html>", picture()[:40], picture(kind="BMP")) :
			self.assertIsNone(shrink(data))
		with patch.object(TranscriptHtml, "MAX_PIXELS", 100) :
			self.assertIsNone(shrink(picture()), "a bomb: small file, huge image")

	def test_an_animation_stays_one(self) :
		made = io.BytesIO()
		frames = [Image.new("RGB", (9, 9), colour) for colour in ("red", "blue")]
		frames[0].save(made, "GIF", save_all=True, append_images=frames[1 :])
		self.assertEqual(shrink(made.getvalue()), Picture("image/gif", made.getvalue()))


class TestDownloading(unittest.IsolatedAsyncioTestCase) :

	def session(self, status=200, chunks=(b"abc", b"def")) :
		async def pieces(_) :
			for chunk in chunks :
				yield chunk

		self.asked = []

		class Response :
			content = SimpleNamespace(iter_chunked=pieces)

			def __init__(self) :
				self.status = status

			async def __aenter__(self) :
				return self

			async def __aexit__(self, *_) :
				return False

		def get(url, allow_redirects) :
			self.asked.append((str(url), allow_redirects))
			return Response()

		return SimpleNamespace(get=get)

	async def test_only_from_discord(self) :
		good = "https://cdn.discordapp.com/attachments/1/2/a.png?ex=1"
		session = self.session()
		self.assertEqual(await Transcripts._download(session, good), b"abcdef")
		self.assertEqual(self.asked, [(good, False)], "a redirect isn't followed")
		self.asked.clear()
		for bad in ("http://cdn.discordapp.com/a", "https://evil.example/a", "https://cdn.discordapp.com.evil.example/a",
		            "https://cdn.discordapp.com@evil.example/", "https://x:y@cdn.discordapp.com/a", "https://cdn.discordapp.com:8443/a",
		            "https://127.0.0.1/a", "file:///etc/passwd", "", "https://[") :
			self.assertIsNone(await Transcripts._download(session, bad), bad)
		self.assertEqual(self.asked, [])

	async def test_limits(self) :
		good = "https://cdn.discordapp.com/a.png"
		self.assertIsNone(await Transcripts._download(self.session(302), good))
		with patch.object(Transcripts, "IMAGE_BYTES", 5) :
			self.assertIsNone(await Transcripts._download(self.session(), good), "bigger than Discord said")

	async def test_what_is_left_out(self) :
		big, small = File("a.png", Transcripts.IMAGE_BYTES + 1, is_image=True), File("b.png", 10, is_image=True)
		with patch.object(Transcripts, "_download", AsyncMock(return_value=picture())) as download :
			await Transcripts._add_images([big, small])
			self.assertIsNone(big.picture)
			self.assertIsNotNone(small.picture)
			with patch.object(Transcripts, "ALL_IMAGES_SECONDS", -1) :
				await Transcripts._add_images([late := File("c.png", 10, is_image=True)])
			self.assertIsNone(late.picture)
		self.assertEqual(download.await_count, 1)


class TestSettings(TranscriptCase) :

	def setUp(self) :
		super().setUp()
		self.approve()

	def test_the_period(self) :
		self.assertEqual(TranscriptSettings.days(GUILD), 730)
		self.set(period=5 * 365)
		self.assertEqual(TranscriptSettings.days(GUILD), 1825)
		for premium in ([], [GUILD]) :
			with patch.object(AccessControl(), "premium", premium), self.assertRaisesRegex(Refused, "5 years at most") :
				self.set(period=5 * 365 + 1)
		with self.assertRaisesRegex(Refused, "at least 30 days") :
			self.set(period=1)

	def test_nonsense_in_the_database(self) :
		for value, days in (("abc", 730), ("1", 730), ("0", 730), ("-5", 730), ("7", 30), ("99999", 1825)) :
			ConfigData().add_key(GUILD, ConfigMapping.TRANSCRIPT_DAYS, value, overwrite=True)
			self.assertEqual(TranscriptSettings.days(GUILD), days, value)

	def test_nothing_is_saved_when_one_part_is_refused(self) :
		with self.assertRaises(Refused) :
			self.set(channel=self.channel(STAFF_ROOM), period=9999)
		self.assertIsNone(TranscriptSettings.channel_of(self.guild))
		with self.assertRaisesRegex(Refused, "Nothing to change") :
			self.set()

	async def test_the_command(self) :
		run = self.command(TicketCommands, "transcripts_settings")
		self.assertIn("2 years", (await run()).answer)
		answer = (await run(channel=self.channel(STAFF_ROOM), stored=365, dm=False)).answer
		for part in (f"<#{STAFF_ROOM}>", "1 year", "DM:** no") :
			self.assertIn(part, answer)
		self.assertIn("are stored for 1 year", self.logged())
		self.assertIn("not posted", (await run(no_channel=True)).answer)
		with self.assertRaisesRegex(Refused, "can't see") :
			TranscriptSettings.change(self.by(MEMBER_2), channel=self.channel(STAFF_ROOM))


if __name__ == "__main__" :
	unittest.main()
