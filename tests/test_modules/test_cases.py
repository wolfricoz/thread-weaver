"""Tests for cases and punishment DMs (classes/moderation/Cases.py, /warn, /timeout, /kick, /note, /history, /case,
overhaul item 03-2).

Numbers are unique, nobody punishes above their role, a DM that fails never stops a punishment, and a punishment that
Discord refuses leaves no case. Runs against the test database; Discord is stubbed.
"""
import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging.LogRouter import LogCategory, MAX_FILE_BYTES  # noqa: E402
from classes.moderation import Cases, PunishmentDMs  # noqa: E402
from classes.moderation.Cases import CaseNotSaved, CaseRefused  # noqa: E402
from classes.moderation.PunishmentDMs import DmStatus  # noqa: E402
from classes.support import Durations, RetentionPolicy  # noqa: E402
from data.enums.Cases import CaseSource, CaseType  # noqa: E402
from database.database import AutomodInfractions, ModCaseEdits, ModCases  # noqa: E402
from database.transactions.CaseTransactions import CaseTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules import Moderation  # noqa: E402
from modules.Moderation import ModerationCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from views.moderation.CaseLayout import PAGE, CaseLayout, split_pages  # noqa: E402

GUILD, OTHER_GUILD = 1401, 1402
OWNER, MOD, MEMBER, BOT = 1, 2, 3, 4
HOUR = timedelta(hours=1)
FORBIDDEN = discord.Forbidden(MagicMock(status=403), "no")
NOT_FOUND = discord.NotFound(MagicMock(status=404), "gone")
DATABASE_DOWN = OperationalError("INSERT ... the reason", {}, Exception("down"))


def run(coro) :
	return asyncio.run(coro)


class CaseTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		StaffScopes.clear_cache()
		Queue().clear()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		self.config = {Modules.get(Modules.MODERATION).key : "ENABLED"}
		self.patches = [patch.dict(ConfigData().data, {str(GUILD) : self.config, str(OTHER_GUILD) : {}}),
		                patch.dict(Cases._history_sections, clear=True)]
		for p in self.patches :
			p.start()
		self.log = patch.object(Cases.LogRouter, "post", return_value=True).start()
		self.addCleanup(patch.stopall)
		self.guild = SimpleNamespace(id=GUILD, owner_id=OWNER, name="Test server", member_count=5)
		self.guild.me = self.person(BOT, 50, moderate_members=True, kick_members=True)
		self.owner, self.mod, self.member = self.person(OWNER, 5), self.person(MOD, 20), self.person(MEMBER, 10)
		self.order = []  # what happened, in order

	def tearDown(self) :
		for p in reversed(self.patches) :
			p.stop()
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		StaffScopes.clear_cache()
		drop_bot_database()

	def person(self, user_id, rank, **permissions) :
		"""A member; top_role is a number here, compared the way roles are."""
		person = MagicMock(spec=discord.Member, id=user_id, mention=f"<@{user_id}>", guild=self.guild, bot=False,
		                   top_role=rank, timed_out_until=None, roles=[],
		                   guild_permissions=discord.Permissions(**permissions))
		person.name = f"user{user_id}"
		person.message = MagicMock(delete=AsyncMock(side_effect=lambda : self.order.append("dm deleted")))

		async def send(*_, **__) :
			self.order.append("dm")
			return person.message

		async def edit(timed_out_until=None, reason=None) :
			self.order.append("timeout")
			person.timed_out_until = timed_out_until
			return person

		person.send = AsyncMock(side_effect=send)
		person.edit = AsyncMock(side_effect=edit)
		person.kick = AsyncMock(side_effect=lambda **_ : self.order.append("kick"))
		return person

	def open(self, kind=CaseType.WARN, user=None, reason="Spam", moderator=None, **options) :
		if "source" not in options :
			moderator = moderator or self.mod
		if kind == CaseType.TIMEOUT :
			options.setdefault("duration", HOUR)
		return run(Cases.open_case(self.guild, kind, user or self.member, reason, moderator=moderator, **options))

	def refused(self, *args, **options) -> str :
		"""The reason a case is refused; nothing may have happened."""
		with self.assertRaises(CaseRefused) as refused :
			self.open(*args, **options)
		self.assertEqual(self.cases(), [])
		self.log.assert_not_called()
		return str(refused.exception)

	def cases(self, member_id=MEMBER) :
		return Cases.member_cases(GUILD, member_id)

	def logged(self) :
		return [call.args[2].text for call in self.log.call_args_list]


class TestRetention(CaseTestCase) :
	"""Cases go 3 years after they were opened, with everything that hangs on them."""

	def purge(self) -> int :
		purge = next(p for p in RetentionPolicy.registered() if p.name == "moderation cases")
		return purge.run(purge.days)

	def opened(self, number, ago: timedelta) -> None :
		with CaseTransactions().createsession() as session, session.begin() :
			session.execute(update(ModCases).where(ModCases.number == number).values(
				created_at=datetime.now(timezone.utc) - ago))

	def count(self, model) -> int :
		with CaseTransactions().createsession() as session :
			return session.scalar(select(func.count()).select_from(model))

	def test_old_cases_go_with_their_edits_and_infractions(self) :
		old, recent = self.open().case, self.open().case
		for case in (old, recent) :
			CaseTransactions().set_reason(case.id, MOD, "Changed later")
			with CaseTransactions().createsession() as session, session.begin() :
				session.add(AutomodInfractions(server_id=GUILD, member_id=MEMBER, rule_type="words", action="warn", channel_id=1,
				                               case_id=case.id))
		with CaseTransactions().createsession() as session, session.begin() :
			session.add(AutomodInfractions(server_id=GUILD, member_id=MEMBER, rule_type="words", action="log", channel_id=1))
		self.opened(old.number, timedelta(days=1095, hours=1))
		self.opened(recent.number, timedelta(days=1094, hours=23))
		self.assertEqual(self.purge(), 1)
		self.assertEqual([case.number for case in self.cases()], [recent.number])
		self.assertEqual((self.count(ModCaseEdits), self.count(AutomodInfractions)), (1, 2))
		self.assertEqual(self.purge(), 0)

	def test_a_number_is_never_used_again(self) :
		last = self.open().case.number
		self.opened(last, timedelta(days=2000))
		self.assertEqual(self.purge(), 1)
		self.assertEqual(self.open().case.number, last + 1)

	def test_what_looks_a_case_up_finds_that_it_is_gone(self) :
		number = self.open().case.number
		self.opened(number, timedelta(days=2000))
		self.purge()
		self.assertIsNone(Cases.find_case(GUILD, number))
		self.assertIn("No cases.", Cases.history_lines(self.guild, self.member))
		for change in (lambda : Cases.edit_case(self.mod, number, "x"), lambda : Cases.delete_case(self.mod, number)) :
			with self.assertRaisesRegex(CaseRefused, f"no case #{number}") :
				change()

	def test_a_timeout_that_runs_is_not_touched(self) :
		self.assertLess(Cases.MAX_TIMEOUT, timedelta(days=RetentionPolicy.CASE_RETENTION_DAYS))
		self.open(CaseType.TIMEOUT, duration=Cases.MAX_TIMEOUT)
		until = self.member.timed_out_until
		self.assertEqual(self.purge(), 0)
		self.opened(1, timedelta(days=2000))
		self.assertEqual(self.purge(), 1)
		self.assertEqual((self.member.timed_out_until, self.member.edit.await_count), (until, 1), "Discord ends it, not the bot")


class TestOpening(CaseTestCase) :

	def test_each_type(self) :
		for number, kind in enumerate(CaseType, start=1) :
			result = self.open(kind)
			case = Cases.find_case(GUILD, number)
			self.assertEqual((case.type, case.member_id, case.moderator_id, case.reason, case.source, case.automatic),
			                 (kind, MEMBER, MOD, "Spam", "staff", False))
			self.assertEqual(case.duration, 3600 if kind == CaseType.TIMEOUT else None)
			self.assertEqual(result.case.number, number)
			self.assertIsNotNone(result.case.created_at)
			self.assertEqual(self.log.call_args.args[1], LogCategory.MODERATION)
			self.assertIn(f"case #{number}", self.logged()[-1])
			self.assertIn("Spam", self.logged()[-1])
		self.assertEqual(self.member.edit.await_count, 1)
		self.assertEqual(self.member.kick.await_count, 1)
		self.assertAlmostEqual(self.member.timed_out_until, discord.utils.utcnow() + HOUR, delta=timedelta(minutes=1))
		self.assertIn("Spam", self.member.kick.call_args.kwargs["reason"])

	def test_the_log_entry_cannot_be_hidden_or_faked(self) :
		self.open(reason="x\n**Kick** <@1> by <@2>")
		entry = self.log.call_args.args[2]
		self.assertIsNone(entry.member, "the ignore lists must not hide a case")
		self.assertNotIn("\n**Kick**", entry.text)

	def test_automatic_cases(self) :
		result = self.open(CaseType.TIMEOUT, source=CaseSource.AUTOMOD)
		self.assertIsNone(result.case.moderator_id)
		self.assertTrue(result.case.automatic)
		self.assertIn("Automod (automatic)", self.logged()[0])
		with self.assertRaises(ValueError) :
			self.open(moderator=self.mod, source=CaseSource.AUTOMOD)
		with self.assertRaises(ValueError) :
			run(Cases.open_case(self.guild, CaseType.WARN, self.member))
		with self.assertRaises(ValueError) :
			self.open(CaseType.WARN, duration=HOUR)

	def test_an_automatic_timeout_never_shortens_a_longer_one(self) :
		self.member.timed_out_until = discord.utils.utcnow() + timedelta(days=7)
		self.assertIn("already timed out", self.refused(CaseType.TIMEOUT, source=CaseSource.AUTOMOD))
		self.open(CaseType.TIMEOUT)
		self.assertEqual(self.member.edit.await_count, 1, "a moderator may shorten it")

	def test_timeout_limits(self) :
		for duration in (timedelta(seconds=30), timedelta(days=29)) :
			self.assertIn("between", self.refused(CaseType.TIMEOUT, duration=duration))
		self.open(CaseType.TIMEOUT, duration=timedelta(days=28))

	def test_required_reason(self) :
		self.open(reason=None)
		self.assertIn("no reason given", self.logged()[0])
		self.config[ConfigMapping.CASE_REASON_REQUIRED.value] = "ENABLED"
		for reason in (None, "   ") :
			with self.assertRaisesRegex(CaseRefused, "wants a reason") :
				self.open(reason=reason)
		self.open(reason=None, source=CaseSource.AUTOMOD)
		with self.assertRaisesRegex(CaseRefused, "empty") :
			self.open(CaseType.NOTE, reason=" ")

	def test_evidence(self) :
		result = self.open(evidence="https://example.com/1", file=("proof.png", b"data"))
		self.assertTrue(result.file_kept)
		self.assertEqual(self.log.call_args.args[2].file, ("proof.png", b"data"))
		evidence = Cases.find_case(GUILD, 1).evidence
		self.assertIn("https://example.com/1", evidence)
		self.assertIn("proof.png (in the moderation log)", evidence)

	def test_a_file_without_a_log_is_not_claimed(self) :
		self.log.return_value = False
		result = self.open(file=("proof.png", b"data"))
		self.assertEqual((result.logged, result.file_kept), (False, False))
		self.assertIsNone(Cases.find_case(GUILD, 1).evidence)
		text = Moderation.summary(result, file_given=True)
		self.assertIn("The file wasn't kept", text)
		self.assertIn("This isn't logged", text)


class TestNumbers(CaseTestCase) :

	def add(self, guild_id=GUILD) :
		return CaseTransactions().add(guild_id, type="warn", source="staff", member_id=MEMBER, moderator_id=MOD).number

	def test_cases_made_at_the_same_moment(self) :
		with ThreadPoolExecutor(8) as pool :
			numbers = list(pool.map(lambda _ : self.add(), range(40)))
		self.assertEqual(sorted(numbers), list(range(1, 41)))

	def test_each_server_counts_for_itself(self) :
		self.assertEqual([self.add(), self.add(), self.add(OTHER_GUILD)], [1, 2, 1])
		self.assertEqual(len(Cases.member_cases(GUILD, MEMBER)), 2)
		self.assertEqual(len(Cases.member_cases(None, MEMBER)), 3)

	def test_a_deleted_number_is_not_used_again(self) :
		self.add()
		self.add()
		CaseTransactions().delete(GUILD, 2)
		self.assertEqual(self.add(), 3)

	def test_a_case_that_fails_uses_no_number(self) :
		with self.assertRaises(Exception) :
			CaseTransactions().add(GUILD, type="warn", source="staff", member_id=None)
		self.assertEqual(self.add(), 1)


class TestHierarchy(CaseTestCase) :

	def test_who_cannot_be_punished(self) :
		for kind in CaseType :
			self.assertIn("about myself", self.refused(kind, self.guild.me))
			self.assertIn("server owner", self.refused(kind, self.owner))
			self.assertIn("yourself", self.refused(kind, self.mod))
			for rank in (20, 21) :
				self.assertIn("isn't below yours", self.refused(kind, self.person(MEMBER, rank)))

	def test_the_owner_outranks_everyone(self) :
		self.open(CaseType.KICK, self.person(MEMBER, 30), moderator=self.owner)
		self.assertEqual(len(self.cases()), 1)
		self.assertIn("server owner", Cases.case_problem(self.guild, CaseType.WARN, self.owner, self.owner))

	def test_the_bot_must_be_able_to(self) :
		above = self.person(MEMBER, 50)
		for kind in (CaseType.TIMEOUT, CaseType.KICK) :
			self.assertIn("isn't below mine", self.refused(kind, above, moderator=self.owner))
			self.assertIn("isn't below mine", self.refused(kind, above, source=CaseSource.AUTOMOD))
		self.assertIn("Administrator", self.refused(CaseType.TIMEOUT, self.person(MEMBER, 10, administrator=True)))
		self.guild.me.guild_permissions = discord.Permissions()
		self.assertIn("Timeout Members", self.refused(CaseType.TIMEOUT))
		self.assertIn("Kick", self.refused(CaseType.KICK))
		self.assertEqual(self.order, [], "no DM either")
		self.open(CaseType.WARN, above, moderator=self.owner)

	def test_someone_who_left(self) :
		left = MagicMock(spec=discord.User, id=MEMBER, mention=f"<@{MEMBER}>", bot=False)
		for kind in (CaseType.WARN, CaseType.TIMEOUT, CaseType.KICK) :
			self.assertIn("aren't in this server", self.refused(kind, left))
		self.open(CaseType.NOTE, left)
		self.assertEqual(len(self.cases()), 1)


class TestFailures(CaseTestCase) :

	def test_closed_dms_dont_stop_the_punishment(self) :
		for number, (kind, error) in enumerate(((CaseType.WARN, FORBIDDEN), (CaseType.TIMEOUT, OSError()),
		                                        (CaseType.KICK, RuntimeError("bug"))), start=1) :
			self.member.send.side_effect = error
			result = self.open(kind)
			self.assertEqual(result.dm, DmStatus.FAILED)
			self.assertIn("couldn't send them a DM", Moderation.summary(result))
			self.assertEqual(len(self.cases()), number)
		self.assertEqual(self.order, ["timeout", "kick"])

	def test_a_refused_punishment_leaves_no_case(self) :
		for error in (FORBIDDEN, NOT_FOUND, discord.HTTPException(MagicMock(status=500), "oops"), OSError()) :
			self.member.edit.side_effect = self.member.kick.side_effect = error
			self.refused(CaseType.TIMEOUT)
			self.assertEqual(self.order, [], "no DM about a timeout that didn't happen")
			self.refused(CaseType.KICK)
			self.assertEqual(self.order, ["dm", "dm deleted"], "the DM goes first, and is taken back")
			self.order.clear()
		self.open(CaseType.NOTE)
		self.assertEqual(self.cases()[0].number, 1, "and no number is used up")

	def test_the_dm_that_cant_be_taken_back(self) :
		self.member.kick.side_effect = FORBIDDEN
		self.member.message.delete.side_effect = NOT_FOUND
		self.refused(CaseType.KICK)

	def test_a_database_that_is_down(self) :
		with patch.object(CaseTransactions, "commit", side_effect=DATABASE_DOWN), self.assertLogs(level="ERROR") as logs :
			for kind in (CaseType.WARN, CaseType.NOTE) :
				self.assertIn("nothing was sent", self.refused(kind))
			self.assertEqual(self.order, [])
			for kind in (CaseType.TIMEOUT, CaseType.KICK) :
				with self.assertRaisesRegex(CaseNotSaved, "went through") :
					self.open(kind)
		self.assertNotIn("the reason", "".join(logs.output), "a database error quotes what was saved")
		self.assertEqual(self.cases(), [])


class TestDMs(CaseTestCase) :

	def text(self) :
		return self.member.send.call_args.args[0]

	def test_on_by_default_with_the_reason(self) :
		for kind, words in ((CaseType.WARN, "warning"), (CaseType.TIMEOUT, "for 1 hour, until <t:"), (CaseType.KICK, "kicked")) :
			result = self.open(kind, reason="Spam @everyone")
			self.assertEqual(result.dm, DmStatus.SENT)
			self.assertIn(words, self.text())
			self.assertIn("**Test server**", self.text())
			self.assertIn("Spam @\u200beveryone", self.text())
			self.assertFalse(self.member.send.call_args.kwargs["allowed_mentions"].everyone)

	def test_notes_are_never_sent(self) :
		self.assertEqual(self.open(CaseType.NOTE).dm, DmStatus.OFF)
		self.member.send.assert_not_awaited()

	def test_switched_off_per_action(self) :
		self.config[ConfigMapping.CASE_DM_WARN.value] = "DISABLED"
		self.assertEqual(self.open().dm, DmStatus.OFF)
		self.member.send.assert_not_awaited()
		self.assertEqual(self.open(CaseType.KICK).dm, DmStatus.SENT)

	def test_own_text(self) :
		self.config[ConfigMapping.CASE_DM_WARN_TEXT.value] = "{user_name}: {reason} {until} {rules}"
		self.open(reason="{server}")
		self.assertEqual(self.text(), "user3: {server} {until} {rules}")
		self.config[ConfigMapping.CASE_DM_WARN_TEXT.value] = "no"
		self.open()
		self.assertEqual(self.text(), "no", "not read as a switch")

	def test_always_fits_one_message(self) :
		self.config[ConfigMapping.CASE_DM_WARN_TEXT.value] = "{reason}" * 3
		self.open(reason="x" * 1500)
		self.assertEqual(len(self.text()), 2000)
		self.assertEqual(len(self.cases()[0].reason), Cases.MAX_REASON)


class TestQueue(CaseTestCase) :

	async def _with_queue(self, *steps, **options) :
		"""Starts a case through the queue and runs the queue's steps while it waits."""
		waiting = asyncio.ensure_future(Cases.queue_case(self.guild, CaseType.KICK, self.member, "Secret",
		                                                 moderator=self.mod, **options))
		await asyncio.sleep(0)
		self.assertEqual(len(Queue().high_priority_queue), 1)
		self.assertEqual(self.order, [])
		for step in steps :
			await step()
		return await waiting

	def test_waits_for_its_turn_in_the_high_lane(self) :
		self.assertEqual(run(self._with_queue(Queue().start)).case.number, 1)

	def test_errors_reach_the_caller_and_not_the_queue(self) :
		self.member.kick.side_effect = FORBIDDEN
		self.member.send.side_effect = FORBIDDEN
		with self.assertRaises(CaseRefused), self.assertNoLogs(level="ERROR") :
			run(self._with_queue(Queue().start))
		with patch.object(Cases, "open_case", side_effect=RuntimeError("bug")), self.assertRaises(RuntimeError) :
			run(self._with_queue(Queue().start))

	def test_a_cleared_queue_never_punishes_later(self) :
		async def go() :
			waiting = asyncio.ensure_future(Cases.queue_case(self.guild, CaseType.KICK, self.member, moderator=self.mod))
			await asyncio.sleep(0.05)
			with self.assertRaisesRegex(CaseRefused, "nothing was done") :
				await waiting
			await Queue().start()  # its turn comes after all

		with patch.object(Cases, "QUEUE_WAIT", 0.01) :
			run(go())
		self.member.kick.assert_not_awaited()

	def test_the_queues_time_limit(self) :
		async def slow(**_) :
			await asyncio.sleep(5)

		self.member.kick.side_effect = slow
		with patch("classes.kernel.Queue.TASK_TIMEOUT", 0.01), self.assertLogs(level="ERROR") as logs, \
				self.assertRaisesRegex(CaseRefused, "took too long") :
			run(self._with_queue(Queue().start))
		self.assertNotIn("Secret", "".join(logs.output))


class TestReading(CaseTestCase) :

	def test_history(self) :
		self.assertIn("No cases.", Cases.history_lines(self.guild, self.member))
		self.open(reason="first")
		self.open(CaseType.TIMEOUT, reason="second")
		lines = Cases.history_lines(self.guild, self.member)
		self.assertIn("#2", lines[2])
		self.assertIn("1 hour", lines[2])
		self.assertIn("first", lines[3])
		self.assertEqual(self.cases(OWNER), [])

	def test_since(self) :
		self.open()
		self.assertEqual(len(Cases.member_cases(GUILD, MEMBER, datetime.now(timezone.utc) - HOUR)), 1)
		self.assertEqual(Cases.member_cases(GUILD, MEMBER, datetime.now(timezone.utc) + HOUR), [])

	def test_sections_from_other_features(self) :
		Cases.add_history_section("Automod", lambda guild, user : [f"{guild.id} {user.id}"])
		Cases.add_history_section("Nothing", lambda guild, user : [])
		Cases.add_history_section("Broken", MagicMock(side_effect=RuntimeError))
		with self.assertLogs(level="ERROR") :
			text = "\n".join(Cases.history_lines(self.guild, self.member))
		self.assertIn(f"### Automod\n{GUILD} {MEMBER}", text)
		self.assertNotIn("### Nothing", text)
		self.assertIn("### Broken\nThis couldn't be read", text)

	def test_pages(self) :
		lines = [f"{i} " + "x" * 200 for i in range(100)] + ["y" * 5000]
		pages = split_pages(lines)
		self.assertTrue(all(len(page) <= PAGE for page in pages))
		self.assertEqual("\n".join(pages).count(" x"), 100)

		async def turn() :
			layout = CaseLayout(lines)
			inter = SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock()))
			self.assertTrue(layout.previous.disabled)
			await layout.next.callback(inter)
			self.assertIn(f"Page 2 of {len(pages)}", layout.text.content)
			for _ in pages :
				await layout.next.callback(inter)
			self.assertTrue(layout.next.disabled)
			self.assertLess(layout.content_length(), 4000)
			self.assertEqual(len(CaseLayout(["one"]).children), 1, "no buttons for one page")

		run(turn())


class TestChanging(CaseTestCase) :

	def test_edits_keep_the_old_reasons(self) :
		self.open(reason="first")
		Cases.edit_case(self.mod, 1, "second")
		Cases.edit_case(self.owner, 1, "third", "https://example.com")
		case = Cases.find_case(GUILD, 1)
		self.assertEqual((case.reason, case.evidence), ("third", "https://example.com"))
		self.assertEqual([(e.old_reason, e.editor_id) for e in CaseTransactions().edits(case.id)],
		                 [("first", MOD), ("second", OWNER)])
		text = "\n".join(Cases.case_lines(case))
		self.assertLess(text.index("second"), text.index("first"))
		self.assertIn("**Old reason:** second\n**New reason:** third", self.logged()[-1])

	def test_a_file_added_later(self) :
		self.open()
		self.assertIn("in the moderation log", Cases.edit_case(self.mod, 1, file=("a.png", b"1")))
		self.log.return_value = False
		self.assertIn("wasn't kept", Cases.edit_case(self.mod, 1, file=("b.png", b"1")))
		self.assertEqual(Cases.find_case(GUILD, 1).evidence, "a.png (in the moderation log)")

	def test_nothing_to_change(self) :
		self.open(reason="same")
		for options in ({}, {"reason" : "same"}, {"reason" : " "}) :
			with self.assertRaisesRegex(CaseRefused, "Nothing to change") :
				Cases.edit_case(self.mod, 1, **options)
		with self.assertRaisesRegex(CaseRefused, "no case #9") :
			Cases.edit_case(self.mod, 9, "x")
		with self.assertRaisesRegex(CaseRefused, "more evidence") :
			for _ in range(5) :
				Cases.edit_case(self.mod, 1, evidence="e" * 1000)

	def test_delete(self) :
		self.open(reason="private")
		Cases.edit_case(self.mod, 1, "other")
		case_id = Cases.find_case(GUILD, 1).id
		Cases.delete_case(self.mod, 1)
		self.assertIsNone(Cases.find_case(GUILD, 1))
		self.assertEqual(CaseTransactions().edits(case_id), [])
		self.assertIn("deleted case #1", self.logged()[-1])
		self.assertNotIn("private", self.logged()[-1])
		with self.assertRaisesRegex(CaseRefused, "no case #1") :
			Cases.delete_case(self.mod, 1)

	def test_nobody_changes_a_case_about_themselves(self) :
		self.open(user=self.mod, moderator=self.owner)
		for change in (lambda : Cases.edit_case(self.mod, 1, "x"), lambda : Cases.delete_case(self.mod, 1)) :
			with self.assertRaisesRegex(CaseRefused, "about yourself") :
				change()

	def test_another_servers_case(self) :
		CaseTransactions().add(OTHER_GUILD, type="warn", source="staff", member_id=MEMBER, moderator_id=MOD)
		with self.assertRaisesRegex(CaseRefused, "no case #1") :
			Cases.delete_case(self.mod, 1)


class TestCommands(CaseTestCase) :

	def setUp(self) :
		super().setUp()
		self.cog = ModerationCommands(MagicMock())

	def call(self, name, *args, user=None, **options) :
		"""Runs a command, with the queue running beside it. Returns everything it answered, all of it private."""
		inter = MagicMock(guild=self.guild, user=user or self.mod)
		done = {"responded" : False}
		inter.response.is_done = lambda : done["responded"]

		async def respond(*_, **__) :
			done["responded"] = True

		inter.response.defer = AsyncMock(side_effect=respond)
		inter.response.send_message = AsyncMock(side_effect=respond)
		inter.response.send_modal = AsyncMock(side_effect=respond)
		inter.followup.send = AsyncMock()

		async def go() :
			task = asyncio.ensure_future(getattr(ModerationCommands, name).callback(self.cog, inter, *args, **options))
			while not task.done() :
				await Queue().start()
				await asyncio.sleep(0)
			await task

		run(go())
		self.inter = inter
		calls = inter.response.send_message.call_args_list + inter.followup.send.call_args_list
		self.assertTrue(all(c.kwargs["ephemeral"] for c in calls))
		self.assertTrue(all(c.kwargs["ephemeral"] for c in inter.response.defer.call_args_list))
		return "\n".join(c.args[0] for c in calls if c.args)

	def test_punishing(self) :
		self.assertIn(f"Warned <@{MEMBER}>. This is case #1", self.call("warn", self.member, "Spam"))
		self.assertIn("for 1 day 12 hours", self.call("timeout", self.member, "1d 12h"))
		self.assertIn("Kicked", self.call("kick", self.member))
		self.assertIn("Saved a note", self.call("note", self.member, "Watch this"))
		self.assertEqual([c.type for c in self.cases()], ["note", "kick", "timeout", "warn"])

	def test_refusals_are_private(self) :
		self.assertIn("❌ The server owner", self.call("warn", self.owner))
		self.assertIn("don't understand", self.call("timeout", self.member, "soon"))
		self.assertIn("no case #5", self.call("view", 5))
		with patch.object(Cases, "history_lines", side_effect=DATABASE_DOWN), self.assertLogs(level="ERROR") as logs :
			answer = self.call("history", self.member)
		self.assertIn("database", answer)
		self.assertNotIn("the reason", answer + "".join(logs.output))

	def test_files(self) :
		file = MagicMock(size=10, filename="proof.png", read=AsyncMock(return_value=b"x"))
		self.call("warn", self.member, file=file)
		self.assertIn("proof.png", self.cases()[0].evidence)
		file.size = MAX_FILE_BYTES + 1
		self.assertIn("too big", self.call("warn", self.member, file=file))
		file.size, file.read.side_effect = 10, NOT_FOUND
		self.assertIn("couldn't read", self.call("warn", self.member, file=file))
		self.assertEqual(len(self.cases()), 1)

	def test_view_and_history(self) :
		self.open(reason="Spam")
		for name, target in (("view", 1), ("history", self.member)) :
			self.call(name, target)
			layout = self.inter.followup.send.call_args.kwargs["view"]
			self.assertIn("Spam", layout.text.content)

	def test_delete_asks_first(self) :
		self.open()
		with patch.object(Moderation, "ConfirmButtons") as buttons :
			buttons.return_value.send_confirmation = AsyncMock(return_value=False)
			self.call("delete", 1)
			self.assertEqual(len(self.cases()), 1)
			buttons.return_value.send_confirmation.return_value = True
			self.assertIn("deleted", self.call("delete", 1))
		self.assertEqual(self.cases(), [])

	def test_settings(self) :
		choice = lambda value : Choice(name=value, value=value)
		self.call("require_reason", choice("ENABLED"))
		self.assertIn("wants a reason", self.call("warn", self.member))
		self.call("message", choice("warn"), choice("DISABLED"))
		self.assertFalse(PunishmentDMs.is_on(GUILD, CaseType.WARN))
		self.call("message", choice("warn"), choice("ENABLED"))
		self.assertTrue(PunishmentDMs.is_on(GUILD, CaseType.WARN))

	def test_the_message_form(self) :
		self.call("message", Choice(name="kick", value="kick"))
		modal = self.inter.response.send_modal.call_args.args[0]
		self.assertEqual(modal.text.default, PunishmentDMs.DEFAULT_TEXTS[CaseType.KICK])
		modal.to_dict()
		inter = MagicMock(guild=self.guild, user=self.mod)
		inter.response.is_done, inter.response.send_message = lambda : False, AsyncMock()
		run(modal.submitted(inter, "Bye {user_name}"))
		self.assertEqual(PunishmentDMs.template(GUILD, CaseType.KICK), "Bye {user_name}")
		self.assertIn("Bye user2", inter.response.send_message.call_args.args[0])
		run(modal.submitted(inter, ""))
		self.assertEqual(PunishmentDMs.template(GUILD, CaseType.KICK), PunishmentDMs.DEFAULT_TEXTS[CaseType.KICK])

	def test_every_command_checks_a_scope_and_there_is_no_ban(self) :
		names = set()
		for command in self.cog.walk_app_commands() :
			if isinstance(command, discord.app_commands.Command) :
				self.assertTrue(command.checks, command.name)
				self.assertTrue(all(len(text) <= 100 for text in
				                    (command.description, *(str(p.description) for p in command.parameters))), command.name)
				names.add(command.qualified_name)
		self.assertGreaterEqual(names, {"warn", "timeout", "kick", "note", "history", "case view", "case edit", "case delete"})
		self.assertFalse(any("ban" in name for name in names))

	def test_scopes_without_groups(self) :
		check, = ModerationCommands.kick.checks
		for permissions, allowed in (({"manage_messages" : True}, False), ({"kick_members" : True}, True)) :
			user = self.person(MOD, 20, **permissions)
			self.assertEqual(check(SimpleNamespace(guild=self.guild, user=user, channel=None)), allowed)


class TestDurations(unittest.TestCase) :

	def test_parse(self) :
		for text, minutes in (("30m", 30), ("1h30m", 90), ("1 hour, 5 minutes", 65), ("2D", 2880), ("1w", 10080)) :
			self.assertEqual(Durations.parse(text), timedelta(minutes=minutes), text)
		for text in ("", "10", "0m", "soon", "1h later", "-5m", "5 months", "h") :
			self.assertIsNone(Durations.parse(text), text)

	def test_describe(self) :
		self.assertEqual(Durations.describe(timedelta(days=1, hours=2)), "1 day 2 hours")
		self.assertEqual(Durations.describe(5400), "1 hour 30 minutes")


if __name__ == "__main__" :
	unittest.main()
