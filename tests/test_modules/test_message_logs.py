"""Tests for the message log (listeners/MessageLogs.py, overhaul item 04-2).

Deleted and edited messages reach the server's log channel with the right author, channel and text. The text goes
nowhere else: not to the database, the bot's own log or Sentry, also when something fails.
"""
import ast
import logging
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import discord
import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from sqlalchemy import select

from classes.logging import entries
from classes.sentry_privacy import DATA_COLLECTION, scrub_breadcrumb, scrub_event
from database.database import Base, engine
from listeners.MessageLogs import MessageLogs
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_log_router as base
from tests.test_modules.test_sentry_privacy import MemoryTransport

CHAT, MEMBER, OTHER, BOT = 1500, 7001, 7002, 7003
# Built at runtime, so a source line in a Sentry event can't be mistaken for the text itself.
SECRET = "-".join(["k3y", "under", "the", "mat"])
NOW = datetime.now(timezone.utc)


def author(user_id=MEMBER, name="sam_ple") :
	member = MagicMock(spec=discord.Member, id=user_id, mention=f"<@{user_id}>", roles=[])
	member.__str__.return_value = name
	return member


def message(content=SECRET, by=None, message_id=1, files=(), **extra) :
	attachments = [SimpleNamespace(id=number, filename=name) for number, name in enumerate(files)]
	return SimpleNamespace(**{"id" : message_id, "content" : content, "author" : by or author(), "created_at" : NOW,
	                          "attachments" : attachments, "stickers" : [], "embeds" : [], "edited_at" : None,
	                          "jump_url" : "https://discord.com/channels/1/2/3"} | extra)


class MessageLogCase(base.LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.guild.me = SimpleNamespace(id=BOT)
		self.channel(CHAT, view_channel=True)
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == base.GUILD else None)
		self.listener = MessageLogs(self.bot)
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, base.DEFAULT)

	async def deleted(self, cached=None, guild_id=base.GUILD, channel_id=CHAT) :
		await self.listener.on_raw_message_delete(
			SimpleNamespace(guild_id=guild_id, channel_id=channel_id, message_id=1, cached_message=cached))
		await self.drain()

	async def bulk(self, cached, total) :
		await self.listener.on_raw_bulk_message_delete(
			SimpleNamespace(guild_id=base.GUILD, channel_id=CHAT, message_ids=set(range(total)), cached_messages=cached))
		await self.drain()

	async def edited(self, before, after) :
		await self.listener.on_raw_message_edit(
			SimpleNamespace(guild_id=base.GUILD, channel_id=CHAT, message_id=1, cached_message=before, message=after))
		await self.drain()

	def file(self) -> str :
		return self.channels[base.DEFAULT].send.call_args.kwargs["files"][0].fp.read().decode()


class TestDeletes(MessageLogCase) :

	async def test_a_deleted_message_shows_author_channel_and_text(self) :
		await self.deleted(message(files=["cat.png"]))
		text, = self.sent(base.DEFAULT)
		for part in (f"<#{CHAT}>", f"<@{MEMBER}>", "sam\\_ple", f"> {SECRET}", "cat.png") :
			self.assertIn(part, text)
		allowed = self.channels[base.DEFAULT].send.call_args.kwargs["allowed_mentions"]
		self.assertEqual(allowed.to_dict(), discord.AllowedMentions.none().to_dict())

	async def test_an_uncached_message_says_so(self) :
		await self.deleted()
		text, = self.sent(base.DEFAULT)
		self.assertIn(f"<#{CHAT}>", text)
		self.assertIn("not available", text)

	async def test_text_cannot_pose_as_another_entry(self) :
		await self.deleted(message("hello\n🗑️ **Message deleted** in <#1>\n# big\n[a](https://b.c)"))
		text, = self.sent(base.DEFAULT)
		body = text.split("\n")[1 :]
		self.assertTrue(all(line.startswith("> ") for line in body), body)
		self.assertNotIn("**Message", "\n".join(body))
		self.assertIn("> \\# big", body)

	async def test_a_long_message_comes_as_a_file_too(self) :
		await self.deleted(message("a" * 1500 + SECRET))
		text, = self.sent(base.DEFAULT)
		self.assertLess(len(text), 1300)
		self.assertEqual(self.file(), "a" * 1500 + SECRET)

	async def test_a_message_with_only_a_file_or_embed(self) :
		await self.deleted(message("", embeds=[object()], stickers=[SimpleNamespace(name="wave")]))
		text, = self.sent(base.DEFAULT)
		self.assertIn("(no text)", text)
		self.assertIn("With: wave", text)
		self.assertIn("With an embed", text)

	async def test_what_is_not_logged(self) :
		await self.deleted(message(by=author(BOT)))
		await self.deleted(message(), guild_id=None)
		await self.deleted(message(), guild_id=999)
		self.set(ConfigMapping.LOG_IGNORED_CHANNELS, CHAT)
		await self.deleted(message())
		await self.deleted()
		self.set(ConfigMapping.LOG_IGNORED_CHANNELS, 1777)  # a channel the bot can't find is still recognised
		await self.deleted(channel_id=1777)
		self.set(ConfigMapping.LOG_IGNORED_USERS, MEMBER)
		await self.deleted(message())
		self.assertEqual(self.sent(base.DEFAULT), [])

	async def test_nothing_is_done_while_the_module_is_off(self) :
		self.switch(False)
		self.bot.get_guild = MagicMock()
		with patch.object(entries, "message_deleted") as built, patch.object(entries, "message_edited") as edited, \
				patch.object(entries, "messages_deleted") as bulk :
			await self.deleted(message())
			await self.edited(message("a"), message("b"))
			await self.bulk([message()], 1)
		for untouched in (built, edited, bulk, self.bot.get_guild) :
			untouched.assert_not_called()


class TestBulkDeletes(MessageLogCase) :

	async def test_the_messages_come_as_one_file(self) :
		await self.bulk([message("second\nline", message_id=2, by=author(OTHER, "olive"), files=["b.txt"]), message()], 5)
		text, = self.sent(base.DEFAULT)
		self.assertIn("5 messages deleted at once", text)
		self.assertIn("has 2 of them", text)
		self.assertNotIn(SECRET, text)
		blocks = self.file().split("\n\n")
		self.assertIn(f"sam_ple ({MEMBER})\n    {SECRET}", blocks[0])
		self.assertIn(f"olive ({OTHER})\n    second\n    line\n    (files: b.txt)", blocks[1])

	async def test_without_cached_messages(self) :
		await self.bulk([], 3)
		self.assertIn("not available", self.sent(base.DEFAULT)[0])

	async def test_ignored_members_are_left_out(self) :
		self.set(ConfigMapping.LOG_IGNORED_USERS, MEMBER)
		await self.bulk([message()], 1)
		self.assertEqual(self.sent(base.DEFAULT), [])
		await self.bulk([message(), message("kept", message_id=2, by=author(OTHER))], 2)
		self.assertIn("has 1 of them", self.sent(base.DEFAULT)[0])
		self.assertNotIn(SECRET, self.file())


class TestEdits(MessageLogCase) :

	async def test_before_and_after(self) :
		await self.edited(message("old text"), message("new text"))
		text, = self.sent(base.DEFAULT)
		self.assertLess(text.index("> old text"), text.index("> new text"))
		for part in (f"<@{MEMBER}>", f"<#{CHAT}>", "https://discord.com/channels/1/2/3") :
			self.assertIn(part, text)

	async def test_a_removed_file_is_an_edit(self) :
		after = message("same")
		await self.edited(message("same", files=["plan.pdf"]), after)
		self.assertIn("Files removed: plan.pdf", self.sent(base.DEFAULT)[0])

	async def test_previews_pins_and_own_messages_are_not_edits(self) :
		await self.edited(message("same"), message("same", embeds=[object()]))
		await self.edited(None, message("x"))
		await self.edited(None, message("x", edited_at=NOW - timedelta(days=2)))
		await self.edited(message("a", by=author(BOT)), message("b", by=author(BOT)))
		self.assertEqual(self.sent(base.DEFAULT), [])

	async def test_an_uncached_edit_shows_the_new_text(self) :
		await self.edited(None, message("new text", edited_at=datetime.now(timezone.utc)))
		text, = self.sent(base.DEFAULT)
		self.assertIn("content not available", text)
		self.assertIn("> new text", text)

	async def test_a_long_edit_has_both_in_the_file(self) :
		await self.edited(message("a" * 1200), message("b" * 1200))
		self.assertIn("a" * 1200, self.file())


class TestTheTextStaysInTheLogChannel(MessageLogCase) :
	"""Not in the database, the bot's own log or Sentry."""

	def setUp(self) :
		super().setUp()
		self.transport = MemoryTransport()
		# The same options as main.py.
		sentry_sdk.init(dsn="https://public@o0.ingest.de.sentry.io/0", transport=self.transport,
		                data_collection=DATA_COLLECTION, before_send=scrub_event, before_breadcrumb=scrub_breadcrumb,
		                default_integrations=False, integrations=[
				LoggingIntegration(breadcrumb_level=logging.WARNING, level=None, event_level=logging.ERROR)])

	def tearDown(self) :
		sentry_sdk.get_client().close()
		sentry_sdk.init()
		super().tearDown()

	async def every_event(self) :
		await self.deleted(message())
		await self.bulk([message()], 1)
		await self.edited(message(), message(f"{SECRET} again"))

	def payload(self) -> str :
		sentry_sdk.flush()
		return "\n".join(self.transport.envelopes)

	async def test_when_all_goes_well(self) :
		with self.assertLogs(level="DEBUG") as logs :
			logging.debug("so there is always one line")
			await self.every_event()
		self.assertIn(SECRET, "".join(self.sent(base.DEFAULT)))
		self.assertNotIn(SECRET, "\n".join(logs.output))
		self.assertNotIn(SECRET, self.payload())
		with engine.connect() as connection :
			for table in Base.metadata.sorted_tables :
				self.assertNotIn(SECRET, repr(connection.execute(select(table)).all()), table.name)

	async def test_when_an_entry_cannot_be_built(self) :
		def fail(*args) :
			raise ValueError(f"can't show {SECRET}")

		with patch.object(entries, "who", fail), self.assertLogs(level="DEBUG") as logs :
			await self.deleted(message())
			await self.edited(message(), message("other"))
			with patch.object(entries, "one_line", fail) :
				await self.bulk([message()], 1)
		self.assertEqual(sum("Could not log a message event" in line for line in logs.output), 3)
		self.assertNotIn(SECRET, "\n".join(logs.output))
		payload = self.payload()
		self.assertIn("Could not log a message event", payload, "the error itself must still arrive")
		self.assertNotIn(SECRET, payload)

	async def test_when_discord_refuses_the_entry(self) :
		error = discord.HTTPException(SimpleNamespace(status=400, reason=""), f"bad text {SECRET}")
		self.channels[base.DEFAULT].send.side_effect = error
		with self.assertLogs(level="DEBUG") as logs :
			await self.every_event()
		self.assertIn("was lost: HTTPException 400", "\n".join(logs.output))
		self.assertNotIn(SECRET, "\n".join(logs.output))
		self.assertNotIn(SECRET, self.payload())


class TestCache(unittest.TestCase) :

	def test_the_bot_remembers_more_than_the_default(self) :
		"""Read, not imported: importing main.py starts the bot."""
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		with open(os.path.join(root, "main.py"), encoding="utf-8") as file :
			tree = ast.parse(file.read())
		sizes = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
		         and getattr(node.targets[0], "id", "") == "MESSAGE_CACHE"]
		used = [keyword.value.id for node in ast.walk(tree) if isinstance(node, ast.Call)
		        for keyword in node.keywords if keyword.arg == "max_messages"]
		self.assertEqual((sizes, used), ([10_000], ["MESSAGE_CACHE"]))


if __name__ == "__main__" :
	unittest.main()
