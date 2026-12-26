"""Tests for how ticket transcripts are encrypted (classes/tickets/TranscriptCrypto.py), and for the migration that adds the
columns for it. The keys are made here; a real one is only ever in .env."""
import importlib.util
import os
import secrets
import unittest
import zlib
from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy import select, update

from classes.automation.common import Refused
from classes.gdpr import Pending
from classes.kernel.ConfigData import ConfigData
from classes.tickets import Tickets, TranscriptCrypto as Crypto, TranscriptDeletion, TranscriptSettings, Transcripts
from classes.tickets.TranscriptCrypto import DECISION, HTML, MARK, Unreadable
from database.database import TicketTranscripts, create_bot_database, drop_bot_database, engine
from database.transactions.TranscriptTransactions import TranscriptTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tasks import TranscriptTask
from tests.test_modules.test_ticket_panels import GUILD, HELPER, MEMBER_2, OWNER
from tests.test_modules.test_transcript_retention import RetentionCase, save

MIGRATION = "b91e6d3a47f5_transcript_columns.py"
SECRET = b"my cat is stuck in the tree"


class KeyCase(unittest.TestCase) :

	def setUp(self) :
		self.key, self.other = secrets.token_hex(32), secrets.token_hex(32)
		self.use(self.key)

	def use(self, key, *old) :
		keys = patch.dict("os.environ", {Crypto.KEY : key, Crypto.OLD_KEYS : ",".join(old)})
		keys.start()
		self.addCleanup(keys.stop)


class TestSealing(KeyCase) :

	def test_there_and_back(self) :
		sealed = Crypto.pack(SECRET, 1, 2)
		self.assertEqual(Crypto.unpack(sealed, 1, 2), SECRET)
		self.assertNotIn(SECRET, sealed)
		self.assertNotIn(zlib.compress(SECRET), sealed)
		note = Crypto.seal_text("één reden", 1, 2, MARK)
		self.assertEqual(Crypto.unseal_text(note, 1, 2, MARK), "één reden")

	def test_never_the_same_twice(self) :
		"""A nonce that is used again would give the text away."""
		start = Crypto.NAME_BYTES
		nonces = {Crypto.seal(SECRET, 1, 2, HTML)[start :start + Crypto.NONCE_BYTES] for _ in range(500)}
		self.assertEqual(len(nonces), 500)

	def test_compressed_first(self) :
		"""The other way around, 8 MB would hold a lot less."""
		text = b"the same words again " * 50_000
		self.assertLess(len(Crypto.pack(text, 1, 2)), len(text) // 100)
		self.assertEqual(len(Crypto.pack(text, 1, 2)) - len(zlib.compress(text)), 8 + 12 + 16)

	def test_only_in_its_own_place(self) :
		sealed = Crypto.seal(SECRET, 1, 2, HTML)
		for place in ((3, 2, HTML), (1, 3, HTML), (1, 2, MARK), (12, 2, HTML), (1, 22, HTML)) :
			with self.subTest(place=place), self.assertRaisesRegex(Unreadable, "damaged or changed") :
				Crypto.unseal(sealed, *place)

	def test_changed_bytes(self) :
		sealed = Crypto.seal(SECRET, 1, 2, HTML)
		for place in (Crypto.NAME_BYTES, Crypto.NAME_BYTES + Crypto.NONCE_BYTES, len(sealed) - 1) :
			changed = bytearray(sealed)
			changed[place] ^= 1
			with self.subTest(place=place), self.assertRaisesRegex(Unreadable, "damaged or changed") :
				Crypto.unseal(bytes(changed), 1, 2, HTML)
		with self.assertRaisesRegex(Unreadable, "damaged or changed") :
			Crypto.unseal(sealed[:Crypto.NAME_BYTES + 5], 1, 2, HTML)
		for nothing in (b"", b"x", zlib.compress(SECRET)) :
			with self.assertRaises(Unreadable) :
				Crypto.unseal(nothing, 1, 2, HTML)
		for text in ("", "not base64!", "é") :
			with self.assertRaises(Unreadable) :
				Crypto.unseal_text(text, 1, 2, MARK)

	def test_another_key(self) :
		sealed = Crypto.seal(SECRET, 1, 2, HTML)
		self.use(self.other)
		self.assertFalse(Crypto.can_read(Crypto.key_id_of(sealed)))
		with self.assertRaisesRegex(Unreadable, "don't have the key") :
			Crypto.unseal(sealed, 1, 2, HTML)

	def test_a_replaced_key(self) :
		before = Crypto.pack(SECRET, 1, 2)
		self.use(self.other, secrets.token_hex(32), self.key)
		after = Crypto.pack(SECRET, 1, 2)
		self.assertEqual((Crypto.unpack(before, 1, 2), Crypto.unpack(after, 1, 2)), (SECRET, SECRET))
		self.assertNotEqual(Crypto.key_id_of(before), Crypto.key_id_of(after))
		self.assertTrue(Crypto.can_read(Crypto.key_id_of(before)))

	def test_no_key(self) :
		sealed = Crypto.seal(SECRET, 1, 2, HTML)
		for bad in ("", "  ", "secret", self.key[:-1], self.key + "00", "g" * 64) :
			self.use(bad)
			with self.subTest(length=len(bad)) :
				self.assertIsNotNone(Crypto.problem())
				with self.assertRaisesRegex(Refused, "no valid key") :
					Crypto.seal(SECRET, 1, 2, HTML)
				with self.assertRaisesRegex(Unreadable, "don't have the key") :
					Crypto.unseal(sealed, 1, 2, HTML)

	def test_a_key_is_never_shown(self) :
		"""Not in a log, and not in an error or what led to it."""
		half, sealed = self.key[:40], Crypto.seal(SECRET, 1, 2, HTML)
		changed = sealed[:-1] + bytes([sealed[-1] ^ 1])
		self.use(self.key, half)
		with self.assertLogs(level="DEBUG") as logs :
			Crypto.report({"00" * 8 : 3})
			self.use(half)
			Crypto.report({})
		self.use(self.key)
		with self.assertRaises(Unreadable) as failed :
			Crypto.unseal(changed, 1, 2, HTML)
		said = "\n".join([*logs.output, str(failed.exception), repr(failed.exception)])
		self.assertNotIn(half[:10], said)
		self.assertNotIn(Crypto.key_id_of(sealed), self.key)

	def test_what_the_log_says_at_the_start(self) :
		mine = Crypto.key_id_of(Crypto.seal(SECRET, 1, 2, HTML))
		with self.assertNoLogs(level="WARNING") :
			Crypto.report({mine : 5})
		with self.assertLogs(level="WARNING") as logs :
			Crypto.report({mine : 5, "ab" * 8 : 2, "" : 1})
		self.assertIn("3 stored transcripts can't be read", logs.output[0])
		self.use("")
		with self.assertLogs(level="WARNING") as logs :
			Crypto.report({})
		self.assertIn("TRANSCRIPT_KEY isn't set", logs.output[0])
		self.use("abc", "def")
		with self.assertLogs(level="WARNING") as logs :
			Crypto.report({})
		self.assertIn("64 characters", logs.output[0])
		self.assertIn("1 of the keys in TRANSCRIPT_OLD_KEYS", logs.output[1])


class TestStored(RetentionCase) :
	"""The same, through the database and the bot."""

	def raw(self, number=1) -> bytes :
		with TranscriptTransactions().createsession() as session :
			return session.scalar(select(TicketTranscripts.html).where(TicketTranscripts.ticket_number == number))

	async def test_nothing_readable_is_stored(self) :
		await self.closed(self.message(SECRET.decode()), reason="Cat is down")
		row, = self.stored()
		raw = self.raw()
		self.assertNotIn(SECRET, raw)
		with self.assertRaises(zlib.error) :
			zlib.decompress(raw[20 :])
		self.assertEqual((row.key_id, row.size), (Crypto.key_id_of(raw), len(raw)))
		self.assertIn(SECRET.decode(), self.html_of(row).text)

	async def test_nothing_is_written_to_the_disk(self) :
		with patch("builtins.open", side_effect=AssertionError("a file")), patch("tempfile.TemporaryFile", side_effect=AssertionError) :
			await self.closed(self.message(SECRET.decode(), files=[("a.png", 10)]))
		self.assertEqual(len(self.stored()), 1)

	async def test_the_limit_counts_what_is_stored(self) :
		kind = self.type()
		await self.closed(self.message("Hi"), kind=kind)
		size = self.stored()[0].size
		with patch.object(Transcripts, "MAX_STORED", size - 40) :  # encrypting adds 36 bytes
			await self.closed(self.message("Hi"), kind=kind)
		self.assertEqual(len(self.stored()), 1)

	def test_a_row_that_was_moved(self) :
		save(GUILD, 1)
		save(GUILD, 2)
		with TranscriptTransactions().createsession() as session :
			session.execute(update(TicketTranscripts).where(TicketTranscripts.ticket_number == 2).values(html=self.raw(1)))
			session.commit()
		with self.assertRaises(Unreadable) :
			self.html_of(TranscriptTransactions().get(GUILD, 2))

	async def test_without_a_key(self) :
		kind = self.type()
		ticket, thread = await self.open(kind)
		self.assertIn("I store a copy", self.sent[0][1]["content"])
		self.keys("")
		self.assertFalse(TranscriptSettings.is_on(GUILD))
		self.assertIn("no valid key", TranscriptSettings.show(self.guild))
		with self.assertRaisesRegex(Refused, "no valid key") :
			TranscriptSettings.check_switch_on(self.by(OWNER), 730)
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		self.sent.clear()
		await self.open(kind, MEMBER_2)
		self.assertIn("I don't store what is written", self.sent[0][1]["content"])
		self.assertEqual((self.stored(), self.dms), ([], []))

	async def test_a_lost_key_doesnt_stop_a_deletion(self) :
		save(GUILD, 1)
		self.keys("")
		with self.assertRaisesRegex(Refused, "don't have the key") :
			await TranscriptDeletion.delete(self.by(OWNER), 1, "Images", images_only=True)
		answer = await TranscriptDeletion.delete(self.by(OWNER), 1, "It can't be read")
		self.assertIn("your reason isn't saved", answer)
		self.assertEqual(self.stored(), [])
		record, = TranscriptTransactions().deletions(GUILD)[0]
		self.assertIsNone(record.reason)

	def test_what_staff_write_is_encrypted_too(self) :
		save(GUILD, 1)
		row, = self.stored()
		self.assertIsNone(Crypto.text_or_none(None, GUILD, 1, DECISION))
		self.assertIsNone(Crypto.text_or_none("plain text", GUILD, row.ticket_number, DECISION), "no plain text is ever shown")

	async def test_the_start(self) :
		bot = type("Bot", (), {"add_cog" : lambda self, cog : None})()
		with patch.object(TranscriptTask, "TranscriptTask"), patch.object(Crypto, "report") as report :
			async def add_cog(cog) :
				return None

			bot.add_cog = add_cog
			await TranscriptTask.setup(bot)
			report.assert_called_once_with({})
			report.reset_mock()
			with patch.object(Pending, "is_pending", return_value=True) :
				await TranscriptTask.setup(bot)
			report.assert_not_called()

	def test_the_example_says_how(self) :
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		with open(os.path.join(root, ".env.example"), encoding="utf-8") as file :
			text = file.read()
		for name in (Crypto.KEY, Crypto.OLD_KEYS) :
			self.assertIn(f"\n{name}=\n", text, "no key in there")
		self.assertIn("secrets.token_hex(32)", text)
		self.assertNotIn(ConfigMapping.TRANSCRIPT_CHANNEL, text)
		self.assertNotIn(Crypto.KEY, ConfigData().get_guild(GUILD))


class TestMigration(unittest.TestCase) :

	NEW = {"key_id", "without_images", "reminded_days", "marked_days", "mark_reason", "marked_by", "marked_at", "listed_expiry"}

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		spec = importlib.util.spec_from_file_location("transcripts", os.path.join(root, "alembic", "versions", MIGRATION))
		self.migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.migration)

	@staticmethod
	def run_it(conn) :
		from alembic.migration import MigrationContext
		from alembic.operations import Operations
		return Operations.context(MigrationContext.configure(conn))

	@staticmethod
	def columns(conn) -> dict :
		return {c["name"] : c["nullable"] for c in sa.inspect(conn).get_columns("ticket_transcripts")}

	def test_on_a_fresh_database_and_on_the_old_schema(self) :
		with engine.begin() as conn, self.run_it(conn) :
			fresh = self.columns(conn)
			self.migration.upgrade()
			self.assertEqual(self.columns(conn), fresh, "create_all made them already")
			self.migration.downgrade()
			self.assertEqual(set(fresh) - set(self.columns(conn)), self.NEW)
			self.migration.upgrade()
			self.assertEqual(self.columns(conn), fresh)

	def test_without_the_table(self) :
		with engine.begin() as conn, self.run_it(conn) :
			conn.execute(sa.text("DROP TABLE ticket_transcripts CASCADE"))
			self.migration.upgrade()
			self.migration.downgrade()
			self.assertFalse(sa.inspect(conn).has_table("ticket_transcripts"))


if __name__ == "__main__" :
	unittest.main()
