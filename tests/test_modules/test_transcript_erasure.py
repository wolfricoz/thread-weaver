"""Tests for what /gdpr removal does with ticket transcripts (classes/tickets/TranscriptErasure.py and
views/tickets/ErasureReview.py, overhaul item 07-7): servers are warned, can keep what they need, and the member hears it."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from classes.automation.common import Refused
from classes.gdpr import Pending, Registry, Removal
from classes.kernel.AccessControl import AccessControl
from classes.logging.LogRouter import LogCategory
from classes.tickets import Tickets, TranscriptErasure, TranscriptMarks
from classes.tickets.TranscriptErasure import DISPUTE, EVIDENCE, OTHER, RELEASE
from database.database import GdprRemovals, TicketTranscripts
from database.transactions.CaseTransactions import CaseTransactions
from database.transactions.GdprTransactions import GdprTransactions
from database.transactions.ServerTransactions import ServerTransactions
from database.transactions.TicketTransactions import TicketTransactions
from modules.Tickets import TicketCommands
from tasks.TranscriptTask import TranscriptTask
from tests.test_modules.test_ticket_panels import ADMIN, Click, GUILD, HELPER, MEMBER, MEMBER_2, OWNER, http_error
from tests.test_modules.test_transcript_retention import RetentionCase, save
from views.tickets import ErasureReview
from views.tickets.ErasureReview import ReviewButton

GONE = 4242  # a server that the bot left


def later(**time) -> datetime :
	return datetime.now(timezone.utc) + timedelta(**time)


class ErasureCase(RetentionCase) :

	def setUp(self) :
		super().setUp()
		ServerTransactions().add(GONE, "x", "Old place", 5, "", False)
		self.user = self.by(MEMBER)
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None, get_user=lambda i : self.by(i),
		                           guilds=[self.guild])
		router = patch.object(Removal, "LogRouter")
		self.removal_log = router.start().post
		self.addCleanup(router.stop)
		self.addCleanup(TranscriptErasure._tried.clear)
		self.log.return_value = True

	async def ask(self) -> None :
		await Removal.request(self.bot, self.user)
		await self.drain()

	async def due(self, **time) -> int :
		done = await Removal.purge_due(later(**(time or {"days" : 30, "hours" : 1})), self.bot)
		await self.drain()
		return done

	async def check(self) -> None :
		await TranscriptErasure.check(self.bot)
		await self.drain()

	def numbers(self) -> list[int] :
		return [row.ticket_number for row in self.stored()]

	def told(self, user=MEMBER) -> str :
		return "\n".join(message["content"].replace("\\", "") for who, message in self.dms if who == user)

	def case(self, evidence) -> None :
		CaseTransactions().add(GUILD, type="warn", source="staff", member_id=MEMBER, reason="x", evidence=evidence)

	def warnings(self) -> list[str] :
		return [call.args[2].text for call in self.log.call_args_list if "asked for their data" in call.args[2].text]


class TestFlow(ErasureCase) :

	async def test_from_request_to_message(self) :
		for number in (1, 2, 3) :
			save(GUILD, number)
		save(GUILD, 4, opener=MEMBER_2)
		save(GONE, 1)
		self.case("Threats in ticket #3")
		await self.ask()
		self.assertEqual(self.numbers(), [1, 2, 3, 4, 1], "nothing goes at once")

		guild, category, entry = self.log.call_args.args
		self.assertEqual((guild, category, entry.member), (self.guild, LogCategory.MODERATION, None))
		self.assertIn("#1, #2, #3.", entry.text)
		self.assertIn("a reason that staff gave before: #3.", entry.text)
		self.assertEqual(entry.view.children[0].custom_id, f"fm:erasure:{GUILD}:{MEMBER}")
		self.assertIn("#1, #2, #3.", self.told(OWNER))

		self.assertEqual(TranscriptErasure.decide(self.by(ADMIN), [1], DISPUTE), "Kept: #1.")
		self.assertEqual(await self.due(days=27), 0)
		self.assertEqual(self.numbers(), [1, 2, 3, 4, 1])
		self.assertEqual(await self.due(), 1)
		self.assertEqual(self.numbers(), [1, 3, 4])
		message = self.told()
		deleted, kept = message.split("Kept, because")
		self.assertIn("Test, ticket #2", deleted)
		self.assertIn("Old place, ticket #1", deleted)
		self.assertIn("ticket #1: until", kept)
		self.assertIn("a dispute or a legal claim", kept)
		self.assertIn("ticket #3: until", kept)
		self.assertIn("evidence in a moderation case", kept)
		self.assertIn("data protection authority", kept)
		self.assertNotIn(self.by(ADMIN).name, message, "not who decided")

		for row in self.stored() :
			self.assertIsNone(row.erasure_until)
		records = Registry.collect(MEMBER)
		mine = next(section for section in records if section.source.title == "Ticket transcripts")
		self.assertEqual([record.kept for record in mine.records], [True, True])
		self.assertIn("a dispute", mine.records[0].text)

	async def test_what_is_kept_still_expires(self) :
		save(GUILD, 1, left=40)
		await self.ask()
		TranscriptErasure.decide(self.by(OWNER), [1], EVIDENCE)
		await self.due()
		self.assertEqual(self.left(), {1 : 40})

	async def test_a_case_can_be_let_go(self) :
		save(GUILD, 1)
		self.case("ticket 1")
		await self.ask()
		self.assertEqual(TranscriptErasure.decide(self.by(ADMIN), [1], RELEASE), "Not kept: #1.")
		await self.due()
		self.assertEqual(self.numbers(), [])
		self.assertNotIn("Kept", self.told())

	async def test_their_own_words(self) :
		save(GUILD, 1)
		await self.ask()
		with self.assertRaisesRegex(Refused, "Write why") :
			TranscriptErasure.decide(self.by(ADMIN), [1], OTHER, "  ")
		with self.assertRaisesRegex(Refused, "200 characters") :
			TranscriptErasure.decide(self.by(ADMIN), [1], OTHER, "x" * 201)
		with self.assertRaisesRegex(Refused, "from the list") :
			TranscriptErasure.decide(self.by(ADMIN), [1], "case")
		TranscriptErasure.decide(self.by(ADMIN), [1], OTHER, "An unpaid\n order")
		self.assertNotIn("unpaid", self.stored()[0].decision_note, "encrypted")
		self.assertNotIn("unpaid", self.logged())
		await self.due()
		self.assertIn("the server's staff gave this reason: An unpaid order", self.told())

	async def test_asking_again_changes_nothing(self) :
		save(GUILD, 1)
		await self.ask()
		until = self.stored()[0].erasure_until
		await self.ask()
		await self.check()
		self.assertEqual((len(self.warnings()), self.stored()[0].erasure_until), (1, until))
		self.assertEqual(len([who for who, _ in self.dms if who == OWNER]), 1)

	async def test_cancelling(self) :
		save(GUILD, 1)
		await self.ask()
		TranscriptErasure.decide(self.by(ADMIN), [1], EVIDENCE)
		self.guild._remove_member(self.user)
		self.assertTrue(await Removal.cancel(self.bot, self.user))
		self.assertIn("cancelled", self.removal_log.call_args.args[2].text, "also when the member left")
		row, = self.stored()
		self.assertEqual((row.erasure_until, row.warned_at, row.decision, row.decided_by), (None, None, None, None))
		with self.assertRaisesRegex(Refused, "under review any more") :
			TranscriptErasure.decide(self.by(ADMIN), [1], EVIDENCE)
		await self.due()
		self.assertEqual(self.numbers(), [1])

	async def test_a_new_request_looks_again(self) :
		save(GUILD, 1)
		self.case("ticket 1")
		await self.ask()
		await self.due()
		self.assertEqual(self.stored()[0].decision, "case")
		CaseTransactions().delete(GUILD, 1)
		await self.ask()
		self.assertEqual(len(self.warnings()), 2)
		await self.due()
		self.assertEqual(self.numbers(), [], "the case is gone")

	async def test_a_failed_removal_doesnt_tell_the_member_yet(self) :
		save(GUILD, 1)
		await self.ask()
		self.dms.clear()

		def broken(user_id) :
			raise SQLAlchemyError("locked")

		with patch.dict(Registry._sources), self.assertLogs(level="ERROR") :
			tickets = Registry._sources["Tickets"]
			Registry.register("Tickets", tickets.export, broken, tables=(), on_removal="x.")
			self.assertEqual(await self.due(), 0)
		self.assertEqual((self.numbers(), self.dms), ([1], []))
		self.assertEqual(await self.due(), 1)
		self.assertIn("ticket #1", self.told())

	async def test_a_summary_that_fails_doesnt_stop_the_others(self) :
		save(GUILD, 1)
		await self.ask()
		GdprTransactions().add(MEMBER_2, later(days=1))
		of = TranscriptErasure._of
		with patch.object(TranscriptErasure, "_of", side_effect=lambda i : of(i) if i == MEMBER_2 else 1 / 0), \
				self.assertLogs(level="ERROR") :
			self.assertEqual(await self.due(), 1)
		self.assertEqual(self.numbers(), [1])

	async def test_a_member_with_closed_dms(self) :
		save(GUILD, 1)
		await self.ask()
		self.closed_dms = True
		self.assertEqual(await self.due(), 1)
		self.assertEqual(self.numbers(), [])

	async def test_a_member_without_transcripts_gets_no_message(self) :
		GdprTransactions().add(MEMBER, later(days=1))
		self.assertEqual((await self.due(), self.dms), (1, []))

	async def test_a_long_message_is_a_file(self) :
		for number in range(1, 150) :
			save(GUILD, number)
		await self.ask()
		self.assertIn("and 109 more", self.warnings()[0])
		self.assertLess(len(self.warnings()[0]), 1900)
		await self.due()
		(_, message), = [dm for dm in self.dms if dm[0] == MEMBER]
		self.assertIn("ticket #149", self.read(message["file"]).decode())

	async def test_a_staff_member_who_decided(self) :
		save(GUILD, 1)
		await self.ask()
		TranscriptErasure.decide(self.by(ADMIN), [1], EVIDENCE)
		mine = next(section for section in Registry.collect(ADMIN) if section.source.title == "Ticket transcripts")
		self.assertEqual([record.text for record in mine.records], ["Transcript of ticket 1: you decided whether to keep it"])
		self.assertEqual(Registry.erase(ADMIN), [])
		row, = self.stored()
		self.assertEqual((row.decision, row.decided_by), (EVIDENCE, None))
		self.assertIsNotNone(row.erasure_until, "the member's own request goes on")


class TestWarning(ErasureCase) :

	async def test_after_a_restart(self) :
		"""The request was saved, and the bot stopped before it warned anyone."""
		save(GUILD, 1)
		GdprTransactions().add(MEMBER, later(days=20))
		await self.check()
		self.assertEqual(len(self.warnings()), 1)
		self.assertAlmostEqual(self.stored()[0].erasure_until.timestamp(), later(days=20).timestamp(), delta=60)

	async def test_a_ticket_that_closes_later(self) :
		save(GUILD, 1)
		await self.ask()
		save(GUILD, 2)
		await self.check()
		self.assertIn("here: #2.", self.warnings()[1])

	async def test_nobody_could_be_reached(self) :
		save(GUILD, 1)
		self.log.return_value = False
		self.closed_dms = True
		with patch.object(TranscriptErasure, "tell_owner", AsyncMock(return_value=False)) as dm :
			await self.ask()
			self.assertIsNone(self.stored()[0].warned_at)
			await self.check()
			self.assertEqual(dm.await_count, 1, "not every hour")
			TranscriptErasure._tried[GUILD, MEMBER] -= timedelta(days=2)
			dm.return_value = True
			await self.check()
			self.assertEqual(dm.await_count, 2)
		self.assertIsNotNone(self.stored()[0].warned_at)

	async def test_an_owner_with_closed_dms(self) :
		save(GUILD, 1)
		self.closed_dms = True
		await self.ask()
		self.assertIsNotNone(self.stored()[0].warned_at, "the log has it")

	async def test_a_server_the_bot_comes_back_to(self) :
		save(GUILD, 1)
		here, self.bot.get_guild = self.bot.get_guild, lambda i : None
		await self.ask()
		self.assertEqual(self.warnings(), [])
		self.bot.get_guild = here
		await self.check()
		self.assertEqual(len(self.warnings()), 1)

	async def test_a_request_that_was_cancelled_halfway(self) :
		save(GUILD, 1)
		await self.ask()
		GdprTransactions().cancel(MEMBER)
		await self.check()
		self.assertIsNone(self.stored()[0].erasure_until)

	async def test_a_failed_warning_doesnt_stop_the_request(self) :
		with patch.object(TranscriptErasure, "_of", side_effect=SQLAlchemyError("no")), self.assertLogs(level="ERROR") :
			await self.ask()
		self.assertEqual(len(GdprTransactions().rows(select(GdprRemovals))), 1)

	async def test_nothing_before_the_approval(self) :
		save(GUILD, 1)
		with patch.object(Pending, "is_pending", return_value=True) :
			await self.ask()
			await self.check()
			click = await self.command(TicketCommands, "transcripts_review", OWNER)()
			self.assertIn("aren't available yet", click.answer)
			with self.assertRaisesRegex(Refused, "available yet") :
				TranscriptErasure.decide(self.by(OWNER), [1], EVIDENCE)
		self.assertEqual((self.warnings(), self.dms, self.stored()[0].erasure_until), ([], [], None))

	async def test_the_hourly_task(self) :
		task = TranscriptTask.__new__(TranscriptTask)
		task.bot = self.bot
		save(GUILD, 1)
		GdprTransactions().add(MEMBER, later(seconds=-1))
		await TranscriptTask.hourly.coro(task)
		await self.drain()
		self.assertEqual(self.numbers(), [])
		self.assertIn("ticket #1", self.told())


class TestReminders(ErasureCase) :

	async def in_days(self, days) -> list[str] :
		"""So long before the date, the hourly check runs twice. Returns the reminders that the owner got."""
		self.dms.clear()
		with TicketTransactions().createsession() as session :
			session.execute(update(GdprRemovals).values(purge_at=later(days=days, minutes=-5)))
			session.commit()
		for _ in range(2) :
			await self.check()
		return [message["content"] for who, message in self.dms if who == OWNER and "Nobody decided" in message["content"]]

	@staticmethod
	def warned(**ago) -> None :
		with TicketTransactions().createsession() as session :
			session.execute(update(TicketTranscripts).values(warned_at=datetime.now(timezone.utc) - timedelta(**ago)))
			session.commit()

	async def asked_long_ago(self) -> None :
		await self.ask()
		self.warned(days=25)

	async def test_a_week_and_a_day_before(self) :
		save(GUILD, 1)
		save(GUILD, 2)
		await self.asked_long_ago()
		TranscriptErasure.decide(self.by(ADMIN), [2], EVIDENCE)
		self.assertEqual(await self.in_days(8), [])
		text, = await self.in_days(7)
		self.assertIn("#1. Nobody", text)
		self.assertNotIn("#2", text)
		self.assertEqual(await self.in_days(3), [])
		self.assertEqual(len(await self.in_days(1)), 1)
		self.assertEqual(await self.in_days(1), [])

	async def test_not_when_everything_is_decided(self) :
		for number in (1, 2, 3) :
			save(GUILD, number)
		self.case("ticket 3")
		await self.asked_long_ago()
		TranscriptErasure.decide(self.by(ADMIN), [1], EVIDENCE)
		TranscriptErasure.decide(self.by(ADMIN), [2], RELEASE)
		self.assertEqual(await self.in_days(7) + await self.in_days(1), [])

	async def test_not_right_after_the_first_message(self) :
		save(GUILD, 1)
		GdprTransactions().add(MEMBER, later(days=5))
		await self.check()
		self.assertEqual(await self.in_days(5), [])
		self.warned(days=4)
		self.assertEqual(len(await self.in_days(1)), 1)

	async def test_closed_dms(self) :
		save(GUILD, 1)
		await self.asked_long_ago()
		self.closed_dms = True
		self.assertEqual(await self.in_days(7), [])
		self.assertIn("Nobody decided about them yet", self.logged())

	async def test_a_new_request_reminds_again(self) :
		save(GUILD, 1)
		await self.asked_long_ago()
		self.assertEqual(len(await self.in_days(1)), 1)
		await Removal.cancel(self.bot, self.user)
		self.assertIsNone(self.stored()[0].reminded_days)
		await self.asked_long_ago()
		self.assertEqual(len(await self.in_days(7)), 1)


class TestReview(ErasureCase) :

	async def test_a_mark_isnt_enough(self) :
		"""Its reason is shown, and staff decide."""
		with patch.object(AccessControl(), "premium", [GUILD]) :
			for number in range(1, 26) :
				save(GUILD, number)
			TranscriptMarks.mark(self.by(ADMIN), 3650, "An unpaid order " * 12, user_id=MEMBER)
			TranscriptMarks.mark(self.by(ADMIN), 3650, "Short", number=25)
			await self.ask()
			self.assertIn("marked to be kept longer, but that isn't enough now: #1, #2", self.warnings()[0])
			view, = (await self.command(TicketCommands, "transcripts_review", ADMIN)()).views
			text = view.text()
			self.assertIn("#25: goes", text)
			self.assertIn("Marked to keep it longer: Short", text)
			self.assertEqual(text.count("Marked to keep"), 25)
			self.assertLess(len(text), 2000)
			await self.due()
			self.assertEqual(self.numbers(), [])

	async def test_who_may_decide(self) :
		kind = self.type()
		save(GUILD, 1, type_id=kind.id)
		save(GUILD, 2)
		save(GUILD, 3, opener=ADMIN)
		save(GUILD, 4, opener=MEMBER_2)
		await self.ask()
		GdprTransactions().add(ADMIN, later(days=30))
		await self.check()
		for user, numbers in ((OWNER, [3, 2, 1]), (ADMIN, [2, 1]), (HELPER, [1]), (MEMBER, []), (MEMBER_2, [])) :
			with self.subTest(user=user) :
				self.assertEqual([row.ticket_number for row in TranscriptErasure.under_review(self.by(user))], numbers)
		with self.assertRaises(Refused) :
			TranscriptErasure.decide(self.by(HELPER), [2, 3, 4], EVIDENCE)
		self.assertEqual(TranscriptErasure.decide(self.by(HELPER), [1, 2], EVIDENCE), "Kept: #1.")

	def click(self, user=OWNER, guild=True) -> Click :
		client = SimpleNamespace(get_guild=self.bot.get_guild)
		return Click(self.guild if guild else None, self.by(user), client=client)

	async def open(self, user=OWNER) :
		"""Presses the button in the owner's DMs, after a restart."""
		button = ReviewButton.make(GUILD, MEMBER)
		match = ReviewButton.__discord_ui_compiled_template__.fullmatch(button.item.custom_id)
		click = self.click(user, guild=False)
		await (await ReviewButton.from_custom_id(click, button.item, match)).callback(click)
		return click

	async def pick(self, select, *values) -> Click :
		click = self.click()
		select._values = list(values)
		with patch.object(type(select), "values", list(values)) :
			await select.callback(click)
		return click

	async def test_the_buttons(self) :
		self.assertIn(ReviewButton, self.items(), "registered in main.py")
		save(GUILD, 1)
		save(GUILD, 2)
		save(GUILD, 9, opener=MEMBER_2)
		await self.ask()
		opened = await self.open()
		view, = opened.views
		self.assertIn("#1: goes", opened.answer)
		self.assertNotIn("#9", opened.answer)
		self.assertIn("Pick the tickets first", (await self.pick(view.reason, EVIDENCE)).edited["content"])
		await self.pick(view.tickets, "1")
		answer = (await self.pick(view.reason, EVIDENCE)).edited["content"]
		self.assertIn("Kept: #1.", answer)
		self.assertIn("#1: kept, evidence", answer)
		await self.pick(view.tickets, "2")
		modal = (await self.pick(view.reason, OTHER)).modal
		modal.note._value = "Unpaid order"
		click = self.click()
		await modal.on_submit(click)
		self.assertIn("#2: kept, other reason", click.edited["content"])
		await self.due()
		self.assertIn("Unpaid order", self.told())
		self.assertIn("no transcripts here", (await self.open()).answer)

	async def test_someone_else_presses(self) :
		save(GUILD, 1)
		await self.ask()
		self.assertEqual((await self.open(MEMBER_2)).answer, ErasureReview.NOTHING)

	async def test_the_command_and_pages(self) :
		for number in range(1, 31) :
			save(GUILD, number)
		await self.ask()
		view, = (await self.command(TicketCommands, "transcripts_review", ADMIN)()).views
		self.assertEqual([len(view.tickets.options), len(view.children)], [25, 4])
		click = self.click()
		await view.next.callback(click)
		self.assertEqual(len(view.tickets.options), 5)
		self.assertTrue(view.next.disabled)
		self.assertLess(len(click.edited["content"]), 2000)


if __name__ == "__main__" :
	unittest.main()
