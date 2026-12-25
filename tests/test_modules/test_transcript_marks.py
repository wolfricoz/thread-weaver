"""Tests for what staff do with stored ticket transcripts: marking them (TranscriptMarks.py), deleting them or their images
(TranscriptDeletion.py, TranscriptPosting.py), and the list of what expires (TranscriptExpiry.py)."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import discord
from sqlalchemy import select, update

from classes.automation.common import Refused
from classes.gdpr import Pending, Registry
from classes.kernel.AccessControl import AccessControl
from classes.support import RetentionPolicy
from classes.tickets import (Tickets, TranscriptDeletion, TranscriptExpiry, TranscriptMarks, TranscriptPosting, TranscriptRetention,
                             TranscriptSettings)
from classes.tickets.TranscriptCrypto import Unreadable
from database.database import TicketTranscripts, TranscriptDeletions, TranscriptPosts
from database.transactions.TranscriptTransactions import TranscriptTransactions
from modules.Tickets import TicketCommands
from tests.test_modules.test_ticket_panels import ADMIN, GUILD, HELPER, MEMBER, MEMBER_2, OWNER, STAFF_ROOM, http_error
from tests.test_modules.test_transcript_retention import RetentionCase, now, save
from tests.test_modules.test_transcripts import Safe

YEAR = 365
WHY = "The dispute about the order"


class PremiumCase(RetentionCase) :

	def setUp(self) :
		super().setUp()
		premium = patch.object(AccessControl(), "premium", [GUILD])
		premium.start()
		self.addCleanup(premium.stop)

	def mark(self, user=OWNER, period=10 * YEAR, reason=WHY, **which) -> str :
		return TranscriptMarks.mark(self.by(user), period, reason, **which)


class TestMarks(PremiumCase) :

	async def test_one_ticket(self) :
		save(GUILD, 1, age=YEAR)
		save(GUILD, 2, age=YEAR)
		answer = (await self.command(TicketCommands, "transcripts_mark")(10 * YEAR, WHY, 1)).answer
		self.assertIn("#1: until", answer)
		self.assertEqual(self.left(), {1 : 9 * YEAR, 2 : YEAR})
		row, = [row for row in self.stored() if row.ticket_number == 1]
		self.assertNotIn("dispute", row.mark_reason, "encrypted")
		self.assertEqual((TranscriptMarks.reason_of(row), row.marked_by), (WHY, OWNER))
		self.assertIn("marked the transcripts of these tickets", self.logged())
		self.assertNotIn(WHY, self.logged())
		self.assertEqual(self.purge(), 0)

	async def test_all_of_a_member(self) :
		save(GUILD, 1)
		save(GUILD, 2)
		save(GUILD, 3, opener=MEMBER_2)
		self.assertIn("#1", self.mark(user_id=MEMBER))
		self.assertEqual(self.left(), {1 : 10 * YEAR, 2 : 10 * YEAR, 3 : 2 * YEAR})
		await self.command(TicketCommands, "transcripts_unmark")(member=self.by(MEMBER))
		self.assertEqual(self.left(), {1 : 2 * YEAR, 2 : 2 * YEAR, 3 : 2 * YEAR})

	def test_taken_off_after_the_normal_time(self) :
		save(GUILD, 1, age=3 * YEAR, left=5)
		self.mark(number=1)
		self.assertEqual(self.left(), {1 : 7 * YEAR})
		TranscriptMarks.unmark(self.by(OWNER), number=1)
		self.assertEqual(self.left(), {1 : 30})
		row, = self.stored()
		self.assertEqual((row.marked_days, row.mark_reason, row.marked_by, row.marked_at), (None, None, None, None))
		with self.assertRaisesRegex(Refused, "Nothing is marked") :
			TranscriptMarks.unmark(self.by(OWNER), number=1)

	def test_refusals(self) :
		save(GUILD, 1)
		for options, why in (({"number" : 1, "reason" : "  "}, "Write down why"), ({"number" : 1, "reason" : "x" * 201}, "200 characters"),
		                     ({"number" : 1, "period" : 10 * YEAR + 1}, "10 years after it closed"), ({}, "one ticket or one member"),
		                     ({"number" : 1, "user_id" : 5}, "one ticket or one member"), ({"number" : 7}, "no stored transcript"),
		                     ({"number" : 1, "period" : YEAR}, "without a mark")) :
			with self.subTest(why=why), self.assertRaisesRegex(Refused, why) :
				self.mark(**options)
		self.assertIsNone(self.stored()[0].marked_days)

	def test_premium_only_for_marking(self) :
		save(GUILD, 1, age=YEAR)
		self.mark(number=1)
		with patch.object(AccessControl(), "premium", []) :
			with self.assertRaisesRegex(Refused, "needs premium") :
				self.mark(number=1)
			TranscriptMarks.unmark(self.by(OWNER), number=1)
		self.assertEqual(self.left(), {1 : YEAR})

	def test_who_may(self) :
		kind = self.type()
		save(GUILD, 1, type_id=kind.id)
		save(GUILD, 2)
		save(GUILD, 3, opener=ADMIN)
		save(GUILD, 4, age=5 * YEAR + 1, left=9, type_id=kind.id)
		for user, numbers in ((OWNER, {1, 2, 3, 4}), (ADMIN, {1, 2, 4}), (HELPER, {1}), (MEMBER_2, set())) :
			for number in (1, 2, 3, 4) :
				with self.subTest(user=user, number=number) :
					if number in numbers :
						self.mark(user, number=number)
					else :
						with self.assertRaisesRegex(Refused, "no stored transcript") :
							self.mark(user, number=number)

	def test_a_shorter_period_doesnt_touch_a_mark(self) :
		save(GUILD, 1, age=YEAR)
		self.mark(number=1)
		self.assertEqual(self.set(period=90), "")
		self.assertEqual(self.left(), {1 : 9 * YEAR})

	def test_nothing_is_older_than_ten_years(self) :
		save(GUILD, 1, age=10 * YEAR + 1, left=9)
		self.assertEqual(self.purge(), 1)

	async def test_closing_again_keeps_the_mark(self) :
		ticket, thread = await self.closed(self.message("First"))
		self.mark(number=1)
		await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))
		self.says(thread, self.message("Second"))
		await Tickets.close(self.rows.get(ticket.id), thread, self.by(HELPER), None)
		await self.finish()
		self.assertEqual(self.left(), {1 : 10 * YEAR})
		self.assertEqual(TranscriptMarks.reason_of(self.stored()[0]), WHY)

	def test_the_member_and_the_staff_can_see_it(self) :
		save(GUILD, 1)
		self.mark(ADMIN, number=1)
		found = {user : "\n".join(record.text for section in Registry.collect(user) if section.source.title == "Ticket transcripts"
		                          for record in section.records) for user in (MEMBER, ADMIN)}
		self.assertIn(f"Their reason: {WHY}", found[MEMBER])
		self.assertIn("you marked it to be kept longer", found[ADMIN])
		self.assertNotIn(WHY, found[ADMIN])
		self.assertEqual(Registry.erase(ADMIN), [])
		row, = self.stored()
		self.assertEqual((row.marked_by, row.marked_days), (None, 10 * YEAR))


class TestAfterFiveYears(RetentionCase) :

	def test_only_manage_server(self) :
		kind = self.type()
		save(GUILD, 1, type_id=kind.id, age=5 * YEAR - 1, left=9)
		save(GUILD, 2, type_id=kind.id, age=5 * YEAR + 1, left=9)
		for user, numbers in ((OWNER, [2, 1]), (ADMIN, [2, 1]), (HELPER, [1])) :
			member = self.by(user)
			listed = TranscriptRetention.readable_by(member, 0, 50)[0]
			self.assertEqual(sorted((row.ticket_number for row in listed), reverse=True), numbers)
			self.assertEqual([n for n in (2, 1) if TranscriptRetention.may_read(member, TranscriptTransactions().get(GUILD, n))], numbers)


class TestDeleting(RetentionCase) :

	def setUp(self) :
		super().setUp()
		self.set(channel=self.channel(STAFF_ROOM))

	async def made(self) :
		return await self.closed(self.message("My cat", files=[("home-address.png", 10)]), self.message("Oh no", HELPER))

	def posts(self) -> list[int] :
		with TranscriptTransactions().createsession() as session :
			return list(session.scalars(select(TranscriptPosts.message_id)))

	def records(self) -> list :
		return TranscriptTransactions().deletions(GUILD)[0]

	async def delete(self, user=HELPER, number=1, reason="By mistake", images_only=False) -> str :
		return (await self.command(TicketCommands, "transcripts_delete", user)(number, reason, images_only)).answer

	async def test_all_of_it(self) :
		ticket, thread = await self.made()
		message, = self.posts()
		answer = await self.delete()
		self.assertIn("Deleted the transcript of ticket #1", answer)
		self.assertIn("If the member got a copy by DM", answer)
		self.assertEqual((self.stored(), self.posts(), self.deleted), ([], [], [message]))
		record, = self.records()
		self.assertEqual((record.ticket_number, record.deleted_by, record.images_only), (1, HELPER, False))
		self.assertNotIn("mistake", record.reason, "encrypted")
		self.assertEqual(TranscriptDeletion.reason_of(record), "By mistake")
		self.assertIn("deleted the transcript of ticket #1", self.logged())
		self.assertNotIn("By mistake", self.logged())

	async def test_it_doesnt_come_back(self) :
		ticket, thread = await self.made()
		await self.delete()
		await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))
		self.says(thread, self.message("Again"))
		await Tickets.close(self.rows.get(ticket.id), thread, self.by(HELPER), None)
		await self.finish()
		self.assertEqual(self.stored(), [])

	async def test_only_the_images(self) :
		ticket, thread = await self.made()
		before, = self.stored()
		self.assertEqual(len(self.html_of(before).images), 1)
		self.assertIn("Deleted the images in the transcript", await self.delete(images_only=True))
		row, = self.stored()
		html = self.html_of(row)
		self.assertTrue(row.without_images)
		self.assertLess(row.size, before.size)
		self.assertEqual((html.images, row.expires_at), ([], before.expires_at))
		self.assertIn("My cat", html.text)
		self.assertIn("The server's staff deleted it", html.text)
		(message, changes), = self.edits
		self.assertEqual([message], self.posts())
		replaced = Safe(self.read(changes["attachments"][0]))
		self.assertEqual(replaced.images, [])
		for text in (html.text, replaced.text) :
			self.assertNotIn("home-address", text, "a file's name can say as much")
		self.assertEqual([record.images_only for record in self.records()], [True])
		self.assertIn("no images in this transcript", await self.delete(images_only=True))

		await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))
		self.download.reset_mock()
		await Tickets.close(self.rows.get(ticket.id), thread, self.by(HELPER), None)
		await self.finish()
		html = self.html_of(self.stored()[0])
		self.assertEqual(html.images, [], "a new transcript has none either")
		self.assertNotIn("home-address", html.text)
		self.download.assert_not_called()

	async def test_discord_refuses(self) :
		await self.made()
		message, = self.posts()
		self.fails["delete"] = self.fails["edit"] = http_error(403, discord.Forbidden)
		link = f"https://discord.com/channels/{GUILD}/{STAFF_ROOM}/{message}"
		self.assertIn(link, await self.delete(images_only=True))
		self.assertIn(link, await self.delete())
		self.assertIn(link, self.logged())
		self.assertEqual(self.stored(), [], "it's gone here in any case")

	async def test_a_file_that_cant_be_replaced_is_deleted(self) :
		await self.made()
		self.fails["edit"] = http_error(500)
		answer = await self.delete(images_only=True)
		self.assertNotIn("couldn't", answer)
		self.assertEqual(self.deleted, self.posts())

	async def test_someone_deleted_the_message(self) :
		await self.made()
		self.fails["delete"] = http_error(404, discord.NotFound)
		self.assertNotIn("couldn't", await self.delete())

	async def test_deleted_while_the_file_waits_in_the_queue(self) :
		await self.made()
		row, post = self.stored()[0], TranscriptPosting.ChannelPost(self.channel(STAFF_ROOM), 1, "text", b"<p>", ("a.html", b"<p>"), True)
		self.sent.clear()
		TranscriptTransactions().delete(row, deleted_by=OWNER, reason=None)
		await post.send()
		self.assertEqual(self.sent, [])

	async def test_deleted_while_discord_answers(self) :
		await self.made()
		row, rows = self.stored()[0], TranscriptTransactions()
		html = b'<p>text</p><img alt="x" src="data:image/webp;base64,AAAA">'
		send = discord.TextChannel.send

		def during(change) :
			async def slow(channel, *args, **options) :
				sent = await send(channel, *args, **options)
				change()
				return sent
			return patch.object(discord.TextChannel, "send", slow)

		post = TranscriptPosting.ChannelPost(self.channel(STAFF_ROOM), 1, "text", html, ("a.html", html), True)
		with during(lambda : rows.delete_images(row, b"x", "00", deleted_by=OWNER, reason=None)) :
			await post.send()
		self.assertNotIn(b"<img", self.read(self.edits[-1][1]["attachments"][0]))
		with during(lambda : rows.delete(row, deleted_by=OWNER, reason=None)) :
			await post.send()
		self.assertEqual(len(self.deleted), 1)

	async def test_who_may(self) :
		kind = self.type()
		save(GUILD, 1, type_id=kind.id, opener=HELPER)
		save(GUILD, 2)
		for user, number in ((HELPER, 1), (HELPER, 2), (MEMBER, 2), (OWNER, 3)) :
			self.assertIn("no stored transcript", await self.delete(user, number))
		self.assertEqual((len(self.stored()), self.records()), (2, []))
		self.assertIn("Write down why", await self.delete(ADMIN, 1, " "))
		self.assertIn("Deleted", await self.delete(ADMIN, 1))

	async def test_the_record_stays_for_a_year(self) :
		save(GUILD, 1)
		save(GUILD, 2)
		await self.delete(ADMIN, 1)
		await self.delete(ADMIN, 2)
		title = "Ticket transcripts you deleted"
		mine = next(section for section in Registry.collect(ADMIN) if section.source.title == title)
		self.assertIn("By mistake", mine.records[0].text)
		self.assertEqual([record.kept for record in mine.records], [True, True])
		self.assertEqual(Registry.erase(ADMIN), [])
		self.assertEqual({record.deleted_by for record in self.records()}, {ADMIN}, "a moderation record")
		with TranscriptTransactions().createsession() as session :
			session.execute(update(TranscriptDeletions).where(TranscriptDeletions.ticket_number == 1).values(
				deleted_at=now() - timedelta(days=366)))
			session.commit()
		purge = next(purge for purge in RetentionPolicy.registered() if purge.name == "deleted transcripts")
		self.assertEqual((purge.days, purge.run(purge.days)), (365, 1))
		self.assertEqual([record.ticket_number for record in self.records()], [2])

	async def test_damaged(self) :
		save(GUILD, 1)
		with TranscriptTransactions().createsession() as session :
			session.execute(update(TicketTranscripts).values(html=b"nonsense, and longer than a key's name"))
			session.commit()
		with self.assertRaises(Unreadable) :
			await TranscriptDeletion.delete(self.by(OWNER), 1, "x", images_only=True)
		self.assertIn("Deleted", await self.delete(OWNER))


class TestExpiring(RetentionCase) :
	START = datetime(2027, 3, 1, 0, 30, tzinfo=timezone.utc)

	def setUp(self) :
		super().setUp()
		self.addCleanup(TranscriptExpiry._tried.clear)

	def goes(self, number, *date, **more) -> None :
		save(GUILD, number, **more)
		with TranscriptTransactions().createsession() as session :
			session.execute(update(TicketTranscripts).where(TicketTranscripts.ticket_number == number).values(
				expires_at=datetime(*date, tzinfo=timezone.utc)))
			session.commit()

	async def check(self, moment=START) -> list[str] :
		self.dms.clear()
		await TranscriptExpiry.check(self.bot, moment)
		await self.drain()
		return [message["content"] for user, message in self.dms if user == OWNER]

	async def test_one_list(self) :
		self.goes(1, 2027, 4, 30)
		self.goes(2, 2027, 5, 1)
		self.goes(3, 2027, 3, 20)
		text, = await self.check()
		self.assertIn("#1 Help", text)
		self.assertIn("#3 Help", text)
		self.assertNotIn("#2", text)
		self.assertIn("These 2 ticket transcripts", text)
		for way in ("Download", "/ticket transcripts mark", "/ticket transcripts settings") :
			self.assertIn(way, text)
		self.assertNotIn(str(MEMBER) + ">", text)
		TranscriptExpiry._tried.clear()  # as after a restart
		self.assertIsNotNone(TranscriptTransactions().server(GUILD).listed_at)

	async def test_nothing_twice(self) :
		self.goes(1, 2027, 4, 30)
		self.assertEqual(len(await self.check()), 1)
		TranscriptExpiry._tried.clear()
		self.assertEqual(await self.check(self.START + timedelta(days=31)), [], "it was on the list of March")
		self.goes(2, 2027, 5, 30)
		text, = await self.check(self.START + timedelta(days=31))
		self.assertIn("This ticket transcript is", text)
		self.assertNotIn("#1", text)

	async def test_no_list_if_nothing_goes(self) :
		self.goes(1, 2027, 9, 1)
		self.assertEqual(await self.check(), [])

	async def test_closed_dms(self) :
		self.goes(1, 2027, 4, 2)
		self.closed_dms = True
		await self.check()
		self.assertIn("#1 Help", self.logged())

	async def test_nobody_reached(self) :
		self.goes(1, 2027, 4, 2)
		self.closed_dms, self.log.return_value = True, False
		await self.check()
		self.closed_dms = False
		self.assertEqual(await self.check(self.START + timedelta(hours=1)), [], "not every hour")
		self.assertEqual(len(await self.check(self.START + timedelta(days=1, hours=1))), 1)

	async def test_a_long_list_is_a_file(self) :
		for number in range(1, 41) :
			self.goes(number, 2027, 4, 2)
		text, = await self.check()
		self.assertIn("and 25 more, in the file", text)
		self.assertLess(len(text), 2000)
		(_, message), = self.dms
		self.assertEqual(self.read(message["file"]).decode().count("\n"), 39)

	async def test_nothing_before_the_approval(self) :
		self.goes(1, 2027, 4, 2)
		with patch.object(Pending, "is_pending", return_value=True) :
			self.assertEqual(await self.check(), [])

	def test_months(self) :
		december = datetime(2026, 12, 25, 9, tzinfo=timezone.utc)
		self.assertEqual([TranscriptExpiry._month(december, n) for n in (0, 1, 2)],
		                 [datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2027, 1, 1, tzinfo=timezone.utc),
		                  datetime(2027, 2, 1, tzinfo=timezone.utc)])


if __name__ == "__main__" :
	unittest.main()
