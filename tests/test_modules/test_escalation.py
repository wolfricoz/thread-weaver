"""Tests for infraction points and escalation (classes/moderation/Escalation.py, /escalation, overhaul item 03-3).

Reaching a step runs its action once, expired points stop counting, all types at 1 point is plain counting, and an
escalation never sets off another. Runs against the test database; Discord is stubbed.
"""
import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.moderation import Cases, Escalation  # noqa: E402
from data.enums.Cases import CaseSource, CaseType  # noqa: E402
from database.database import ModCases  # noqa: E402
from database.transactions.CaseTransactions import CaseTransactions  # noqa: E402
from database.transactions.EscalationTransactions import EscalationTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules import Moderation  # noqa: E402
from modules.Moderation import ModerationCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402

GUILD, OTHER_GUILD = 1501, 1502
OWNER, MOD, MEMBER, BOT = 1, 2, 3, 4
HOUR = 3600
WARN, TIMEOUT, KICK, NOTE = CaseType.WARN, CaseType.TIMEOUT, CaseType.KICK, CaseType.NOTE


def run(coro) :
	return asyncio.run(coro)


class EscalationTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		StaffScopes.clear_cache()
		Queue().clear()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		self.config = {Modules.get(Modules.MODERATION).key : "ENABLED"}
		self.config_patch = patch.dict(ConfigData().data, {str(GUILD) : self.config, str(OTHER_GUILD) : {}})
		self.config_patch.start()
		self.log = patch.object(Cases.LogRouter, "post", return_value=True).start()
		self.addCleanup(patch.stopall)
		self.guild = SimpleNamespace(id=GUILD, owner_id=OWNER, name="Test server", member_count=5)
		self.guild.me = self.person(BOT, 50, moderate_members=True, kick_members=True)
		self.mod, self.member = self.person(MOD, 20), self.person(MEMBER, 10)
		self.steps = EscalationTransactions()

	def tearDown(self) :
		self.config_patch.stop()
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		StaffScopes.clear_cache()
		drop_bot_database()

	def person(self, user_id, rank, **permissions) :
		person = MagicMock(spec=discord.Member, id=user_id, mention=f"<@{user_id}>", guild=self.guild, bot=False,
		                   top_role=rank, timed_out_until=None, guild_permissions=discord.Permissions(**permissions))
		person.name = f"user{user_id}"

		async def edit(timed_out_until=None, reason=None) :
			person.timed_out_until = timed_out_until
			return person

		person.send, person.kick, person.edit = AsyncMock(), AsyncMock(), AsyncMock(side_effect=edit)
		return person

	def open(self, kind=WARN, source=CaseSource.STAFF, **options) :
		if kind == TIMEOUT :
			options.setdefault("duration", timedelta(minutes=5))
		moderator = self.mod if source == CaseSource.STAFF else None
		return run(Cases.open_case(self.guild, kind, self.member, "Spam", moderator=moderator, source=source, **options))

	def age(self, number, **ago) :
		"""Makes a case older."""
		transactions = CaseTransactions()
		with transactions.createsession() as session :
			session.execute(update(ModCases).where(ModCases.server_id == GUILD, ModCases.number == number)
			                .values(created_at=datetime.now(timezone.utc) - timedelta(**ago)))
			transactions.commit(session)

	def points(self) :
		return Escalation.active_points(GUILD, MEMBER)

	def escalations(self) :
		"""The escalations' own cases, oldest first: type and duration."""
		return [(c.type, c.duration) for c in reversed(Cases.member_cases(GUILD, MEMBER)) if c.source == CaseSource.ESCALATION]


class TestPoints(EscalationTestCase) :

	def test_per_type(self) :
		for kind, total in ((WARN, 1), (TIMEOUT, 3), (KICK, 6), (NOTE, 6)) :
			self.open(kind)
			self.assertEqual(self.points(), total)
		self.assertIn("**Points:** 6", "\n".join(Cases.history_lines(self.guild, self.member)))
		self.assertEqual(Escalation.active_points(OTHER_GUILD, MEMBER), 0)

	def test_own_values(self) :
		self.config |= {"POINTS_WARN" : "5", "POINTS_TIMEOUT" : "0", "POINTS_KICK" : "nonsense"}
		self.assertEqual(Escalation.points_per_type(GUILD), {WARN : 5, TIMEOUT : 0, KICK : 3})
		self.config["POINTS_WARN"] = "1"
		self.assertEqual(Escalation.points_per_type(GUILD)[WARN], 1)

	def test_expire_after_thirty_days(self) :
		self.open()
		self.open()
		self.age(1, days=30, minutes=1)
		self.age(2, days=29, hours=23)
		self.assertEqual(self.points(), 1)


class TestSteps(EscalationTestCase) :

	def setUp(self) :
		super().setUp()
		for points, action, duration in ((3, TIMEOUT, HOUR), (6, TIMEOUT, 24 * HOUR), (9, KICK, None)) :
			self.steps.set(GUILD, points, action, duration)

	def test_each_step_runs_once(self) :
		seen = []
		for _ in range(12) :
			self.member.timed_out_until = None
			result = self.open()
			seen.append(result.escalation.case.type if result.escalation else None)
		self.assertEqual(seen, [None, None, "timeout", None, None, "timeout", None, None, "kick", None, None, None])
		self.assertEqual(self.escalations(), [("timeout", HOUR), ("timeout", 24 * HOUR), ("kick", None)])
		self.assertEqual(self.points(), 12, "the escalations' own cases give no points")

	def test_its_own_case(self) :
		for _ in range(3) :
			result = self.open()
		case = result.escalation.case
		self.assertTrue(case.automatic)
		self.assertEqual((case.number, case.reason), (4, "Reached 3 points"))
		self.assertEqual(len(self.log.call_args_list), 4)
		self.assertIn("Escalation (automatic)", self.log.call_args.args[2].text)
		self.assertIn("Reached 3 points", self.member.send.call_args.args[0])
		text = Moderation.summary(result)
		self.assertIn("case #3", text)
		self.assertIn("Timed out <@3> for 1 hour. This is case #4", text)

	def test_an_escalation_never_sets_off_another(self) :
		self.steps.set(GUILD, 1, TIMEOUT, HOUR)
		self.steps.set(GUILD, 2, TIMEOUT, 2 * HOUR)
		self.config["POINTS_TIMEOUT"] = "100"
		self.open()
		self.assertEqual(len(Cases.member_cases(GUILD, MEMBER)), 2)
		result = self.open(source=CaseSource.ESCALATION)
		self.assertIsNone(result.escalation)

	def test_automod_cases_count(self) :
		for _ in range(3) :
			result = self.open(source=CaseSource.AUTOMOD)
		self.assertIsNotNone(result.escalation)

	def test_only_the_highest_of_several_steps(self) :
		self.config["POINTS_WARN"] = "7"
		self.open()
		self.assertEqual(self.escalations(), [("timeout", 24 * HOUR)])

	def test_a_step_that_was_passed_over_doesnt_run_later(self) :
		self.open(KICK)
		self.assertEqual(self.escalations(), [], "after a kick there is nobody to time out")
		self.open()
		self.assertEqual(self.escalations(), [])

	def test_expired_points_dont_count(self) :
		self.open()
		self.open()
		self.age(1, days=31)
		self.assertIsNone(self.open().escalation)
		self.assertIsNotNone(self.open().escalation)

	def test_reached_again_after_dropping_below(self) :
		for _ in range(3) :
			self.open()
		self.age(1, days=31)
		self.member.timed_out_until = None
		self.assertIsNotNone(self.open().escalation)
		self.assertEqual(len(self.escalations()), 2)

	def test_counting_like_warnings(self) :
		self.config |= {"POINTS_WARN" : "1", "POINTS_TIMEOUT" : "1", "POINTS_KICK" : "1"}
		self.open()
		self.open(TIMEOUT)
		self.assertIsNotNone(self.open().escalation)

	def test_notes_never_escalate(self) :
		self.open()
		self.open()
		self.open(NOTE)
		self.assertEqual(self.escalations(), [])

	def test_cases_made_at_the_same_moment(self) :
		"""Whatever the timing, exactly one of them reaches each step."""
		def add(_) :
			case = CaseTransactions().add(GUILD, type="warn", source="staff", member_id=MEMBER, moderator_id=MOD)
			return Escalation.step_reached(case)

		with ThreadPoolExecutor(8) as pool :
			reached = [step.points for step in pool.map(add, range(12)) if step]
		self.assertEqual(sorted(reached), [3, 6, 9])

	def test_module_off(self) :
		self.config[Modules.get(Modules.MODERATION).key] = "DISABLED"
		for _ in range(3) :
			self.open(source=CaseSource.AUTOMOD)
		self.assertEqual(self.escalations(), [])


class TestFailures(EscalationTestCase) :

	def setUp(self) :
		super().setUp()
		self.steps.set(GUILD, 1, TIMEOUT, HOUR)

	def problem(self, result) :
		self.assertIsNone(result.escalation)
		self.assertEqual(self.escalations(), [])
		self.assertIn(result.escalation_problem, Moderation.summary(result))
		return result.escalation_problem

	def test_a_refused_step_leaves_the_case_and_is_logged(self) :
		self.member.edit.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		self.assertIn("Discord didn't let me", self.problem(self.open()))
		self.assertEqual(len(Cases.member_cases(GUILD, MEMBER)), 1)
		self.assertIn("reached 1 points, but the timeout", self.log.call_args.args[2].text)

	def test_a_longer_timeout_stays(self) :
		self.steps.set(GUILD, 2, TIMEOUT, HOUR)
		until = discord.utils.utcnow() + timedelta(days=7)
		self.assertIn("already timed out", self.problem(self.open(TIMEOUT, duration=timedelta(days=7))))
		self.assertAlmostEqual(self.member.timed_out_until, until, delta=timedelta(minutes=1))

	def test_steps_that_cant_be_read(self) :
		with patch.object(Escalation, "EscalationTransactions", side_effect=OperationalError("x", {}, Exception())), \
				self.assertLogs(level="ERROR") :
			self.assertIn("couldn't check", self.problem(self.open()))


class TestCommands(EscalationTestCase) :

	def call(self, name, *args) :
		inter = MagicMock(guild=self.guild, user=self.mod)
		inter.response.is_done, inter.response.send_message = lambda : False, AsyncMock()
		run(getattr(ModerationCommands, name).callback(ModerationCommands(MagicMock()), inter, *args))
		self.assertTrue(inter.response.send_message.call_args.kwargs["ephemeral"])
		return inter.response.send_message.call_args.args[0]

	def choice(self, value) :
		return Choice(name=value, value=value)

	def test_add_replace_list_and_remove(self) :
		self.assertIn("no steps", self.call("list_steps"))
		self.assertIn("timeout of 1 hour", self.call("add", 3, self.choice("timeout"), "1h"))
		self.call("add", 3, self.choice("timeout"), "2h")
		self.call("add", 9, self.choice("kick"))
		self.assertEqual([(s.points, s.action, s.duration) for s in self.steps.for_server(GUILD)],
		                 [(3, "timeout", 2 * HOUR), (9, "kick", None)])
		self.assertIn("**3 points:** timeout of 2 hours\n- **9 points:** kick", self.call("list_steps"))
		self.assertIn("Nothing happens", self.call("remove", 3))
		self.assertIn("no step at 3", self.call("remove", 3))
		self.assertEqual(len(Queue().normal_priority_queue), 4, "every change is logged")

	def test_wrong_input(self) :
		for args in ((3, self.choice("timeout")), (3, self.choice("kick"), "1h"), (3, self.choice("timeout"), "soon"),
		             (3, self.choice("timeout"), "29d")) :
			self.assertIn("❌", self.call("add", *args))
		self.assertEqual(self.steps.for_server(GUILD), [])
		for points in range(1, Escalation.MAX_STEPS + 1) :
			self.steps.set(GUILD, points, "kick", None)
		self.assertIn("Remove one first", self.call("add", 99, self.choice("kick")))
		self.assertIn("now gets", self.call("add", 1, self.choice("timeout"), "1h"))

	def test_a_missing_permission_is_mentioned(self) :
		self.guild.me.guild_permissions = discord.Permissions()
		self.assertIn("I need the **Timeout Members**", self.call("add", 3, self.choice("timeout"), "1h"))

	def test_points(self) :
		self.assertIn("worth 0 points", self.call("points", self.choice("warn"), 0))
		self.assertEqual(Escalation.points_per_type(GUILD)[WARN], 0)
		self.assertEqual(ConfigData().get_guild(GUILD)[ConfigMapping.POINTS_WARN], "0")

	def test_autocomplete(self) :
		self.steps.set(GUILD, 3, "timeout", HOUR)
		self.steps.set(GUILD, 9, "kick", None)
		inter = SimpleNamespace(guild=self.guild)
		self.assertEqual([c.name for c in run(Moderation._steps(inter, ""))], ["3 points: timeout of 1 hour", "9 points: kick"])
		self.assertEqual([c.value for c in run(Moderation._steps(inter, "9"))], [9])


if __name__ == "__main__" :
	unittest.main()
