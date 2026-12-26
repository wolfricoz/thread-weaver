"""Tests for deleting old error notices from the staff-only AUDIT channel (classes/support/ErrorNotices.py).

Only the bot's own error notices go, after 90 days: nothing else the bot posts there, and nothing that people write. The
channel is a stub that reads like Discord's, and the queue is drained by hand.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.kernel.EmbedReplies import convert
from classes.kernel.Queue import Queue
from classes.support import ErrorNotices, RetentionPolicy
from modules.logs import Logging

BOT, STAFF, OTHER_BOT = 50, 51, 52
NOW = datetime.now(timezone.utc)


class Channel :
	"""The AUDIT channel: newest first, and deleted messages are gone."""

	def __init__(self) :
		self.messages = []
		self.problem = None
		self.reads = 0

	def add(self, days_old: float, content="", author=BOT, files=(), embeds=(), **options) -> int :
		moment = NOW - timedelta(days=days_old)
		message = SimpleNamespace(id=discord.utils.time_snowflake(moment) + len(self.messages), content=content, created_at=moment,
		                          author=SimpleNamespace(id=author, bot=author == BOT), embeds=list(embeds),
		                          attachments=[SimpleNamespace(filename=name) for name in files])

		async def delete() :
			self.messages.remove(message)

		message.delete = delete
		self.messages.append(message)
		return message.id

	async def history(self, limit, before) :
		if self.problem :
			raise self.problem
		self.reads += 1
		edge = before.id if isinstance(before, discord.Object) else discord.utils.time_snowflake(before)
		found = sorted((m for m in self.messages if m.id < edge), key=lambda m : m.id, reverse=True)
		for message in found[:limit] :
			yield message

	async def send(self, content, file=None) :
		"""As it arrives on Discord: in an embed (classes/kernel/EmbedReplies.py)."""
		above, options = convert(content, {})
		self.add(0, above or "", embeds=options["embeds"], files=[file.filename] if file else [])


class NoticeCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		Queue().clear()
		self.channel = Channel()
		self.bot = SimpleNamespace(user=SimpleNamespace(id=BOT), get_channel=lambda i : self.channel if i == 456 else None,
		                           fetch_channel=AsyncMock(), tree=SimpleNamespace(on_error=None))
		for patcher in (patch.dict("os.environ", {"AUDIT" : "456", "DEVCHANNEL" : "123"}), patch.dict(RetentionPolicy._purges),
		                patch("classes.kernel.Queue.asyncio.sleep", new=AsyncMock())) :
			patcher.start()
			self.addCleanup(patcher.stop)
		self.cog = Logging(self.bot)
		self.cog.cog_load()

	def tearDown(self) :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()

	async def day(self) -> None :
		"""The daily run, with everything it queued."""
		purge = next(p for p in RetentionPolicy.registered() if p.name == "error notices")
		self.assertEqual((purge.days, purge.run(purge.days)), (90, 0))
		self.assertEqual((Queue().high_priority_queue, Queue().normal_priority_queue), ([], []))
		while not Queue().empty() :
			await Queue().start()

	def left(self) -> set[int] :
		return {message.id for message in self.channel.messages}


class TestPurge(NoticeCase) :

	async def test_only_old_error_notices_go(self) :
		notice = f"Bookclub 1: sam: warn with arguments x\n{ErrorNotices.reference('ab12' * 8)}"
		for days in (91, 400) :
			self.channel.add(days, notice)
			self.channel.add(days, "Bookclub 1: sam: warn", files=["error.txt"])
		stay = {self.channel.add(89, notice), self.channel.add(91, "Community Weaver is now in 5 servers! It just joined:"),
		        self.channel.add(91, "Sentry event: `ab12` is my server's name, joined"),
		        self.channel.add(91, notice, author=STAFF), self.channel.add(91, "look", author=STAFF, files=["error.txt"]),
		        self.channel.add(91, notice, author=OTHER_BOT), self.channel.add(91, "", files=["report.txt"])}
		await self.day()
		self.assertEqual(self.left(), stay)

	async def test_what_the_error_handler_posts_is_recognised(self) :
		"""Goes through the real error handler, so a change of the text can't break this silently."""
		with patch("modules.logs.SENTRY_URL", "https://sentry.example/?query=") :
			await self.cog._notify_audit("Bookclub 1: sam: warn", "ab12" * 8, "traceback")
		await self.cog._notify_audit("Bookclub 1: sam: warn", None, "traceback")
		self.assertEqual([ErrorNotices.is_error_notice(message, BOT) for message in self.channel.messages], [True, True])

	async def test_it_reads_on_past_other_messages(self) :
		for i in range(250) :
			self.channel.add(100, "chatter", author=STAFF)
		self.channel.add(200, "x", files=["error.txt"])
		await self.day()
		self.assertEqual((len(self.channel.messages), self.channel.reads), (250, 3))

	async def test_a_limit_per_day(self) :
		for i in range(5) :
			self.channel.add(100, "x", files=["error.txt"])
		with patch.object(ErrorNotices, "MAX_DELETED", 2) :
			await self.day()
			self.assertEqual(len(self.channel.messages), 3)
			await self.day()
		await self.day()
		self.assertEqual(self.channel.messages, [])
		for i in range(300) :
			self.channel.add(100, "chatter", author=STAFF)
		self.channel.reads = 0
		with patch.object(ErrorNotices, "MAX_PAGES", 2) :
			await self.day()
		self.assertEqual(self.channel.reads, 2)

	async def test_a_restart_halfway(self) :
		for i in range(3) :
			self.channel.add(100, "x", files=["error.txt"])
		ErrorNotices.queue_purge(self.bot, 90)
		await Queue().start()
		await Queue().start()
		self.assertEqual(len(self.channel.messages), 2)
		self.tearDown()
		await self.day()
		self.assertEqual(self.channel.messages, [])

	async def test_no_channel_or_no_permission(self) :
		self.channel.add(100, "x", files=["error.txt"])
		self.channel.problem = discord.Forbidden(MagicMock(status=403), "no")
		with self.assertLogs(level="WARNING") as logs :
			await self.day()
		self.assertIn("Read Message History", "\n".join(logs.output))
		with patch.dict("os.environ", {"AUDIT" : ""}) :
			await self.day()
		self.assertEqual(len(self.channel.messages), 1)


if __name__ == "__main__" :
	unittest.main()
