"""Tests for timed actions (classes/kernel/Scheduler.py, tasks/SchedulerTask.py, overhaul item 01-13).

A registered action runs within a minute of its time, also after a restart, and a cancelled one never runs.
Runs against the test database; the queue is drained by hand instead of by its loop.
"""
import asyncio
import logging
import unittest
from datetime import datetime, timedelta, timezone

from classes.kernel import Scheduler
from classes.kernel.Queue import Queue
from database.database import create_bot_database, drop_bot_database
from database.transactions.ScheduledActionTransactions import ScheduledActionTransactions
from database.transactions.ServerTransactions import ServerTransactions

GUILD = 301
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def drain() :
	async def run() :
		while not Queue().empty() :
			await Queue().start()

	asyncio.run(run())


class SchedulerTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(GUILD, "owner", "Scheduler test", 10, None)
		Queue().clear()
		self.handlers = dict(Scheduler._handlers)
		Scheduler._handlers.clear()
		Scheduler._queued.clear()
		self.ran = []

		async def handler(action) :
			self.ran.append(action)

		Scheduler.register("unlock", handler)

	def tearDown(self) :
		Queue().clear()
		Scheduler._handlers.clear()
		Scheduler._handlers.update(self.handlers)
		Scheduler._queued.clear()
		drop_bot_database()


class TestRunning(SchedulerTestCase) :

	def test_runs_once_its_time_has_come(self) :
		action_id = Scheduler.schedule(GUILD, "unlock", NOW + timedelta(minutes=5), target_id=55,
		                               details={"reason" : "night lock"})
		self.assertEqual(Scheduler.run_due(NOW), 0, "not due yet")
		self.assertEqual(Scheduler.run_due(NOW + timedelta(minutes=5)), 1)
		drain()
		self.assertEqual(len(self.ran), 1)
		action = self.ran[0]
		self.assertEqual((action.id, action.guild_id, action.kind, action.target_id), (action_id, GUILD, "unlock", 55))
		self.assertEqual(action.details, {"reason" : "night lock"})
		self.assertEqual(action.run_at, NOW + timedelta(minutes=5))
		self.assertIsNone(ScheduledActionTransactions().get(action_id), "removed once it has run")

	def test_survives_a_restart(self) :
		Scheduler.schedule(GUILD, "unlock", NOW - timedelta(hours=3), target_id=1)
		# A restart: the handlers are registered again from scratch and nothing is in memory.
		handler = Scheduler._handlers["unlock"]
		Scheduler._handlers.clear()
		Scheduler._queued.clear()
		Scheduler.register("unlock", handler)
		Scheduler.run_due(NOW)
		drain()
		self.assertEqual([a.target_id for a in self.ran], [1], "an action due while the bot was down still runs")

	def test_not_queued_twice_while_waiting(self) :
		Scheduler.schedule(GUILD, "unlock", NOW)
		self.assertEqual(Scheduler.run_due(NOW), 1)
		self.assertEqual(Scheduler.run_due(NOW + timedelta(minutes=1)), 0, "still waiting in the queue")
		drain()
		self.assertEqual(len(self.ran), 1)

	def test_naive_time_is_utc(self) :
		action_id = Scheduler.schedule(GUILD, "unlock", datetime(2026, 12, 20, 12, 0))
		self.assertEqual(Scheduler.pending(GUILD)[0].run_at, NOW)
		self.assertEqual(Scheduler.pending(GUILD)[0].id, action_id)

	def test_failing_handler_is_removed_not_retried(self) :
		async def broken(action) :
			raise RuntimeError("channel gone")

		Scheduler.register("broken", broken)
		action_id = Scheduler.schedule(GUILD, "broken", NOW)
		Scheduler.run_due(NOW)
		with self.assertLogs(level=logging.ERROR) as logs :
			drain()
		self.assertIn("channel gone", "\n".join(logs.output))
		self.assertIsNone(ScheduledActionTransactions().get(action_id))

	def test_kind_without_a_handler_waits(self) :
		action_id = Scheduler.schedule(GUILD, "temp_role", NOW)
		self.assertEqual(Scheduler.run_due(NOW), 0)
		self.assertIsNotNone(ScheduledActionTransactions().get(action_id), "kept until its feature registers")


class TestCancelling(SchedulerTestCase) :

	def test_cancelled_action_never_runs(self) :
		Scheduler.schedule(GUILD, "unlock", NOW, target_id=7)
		Scheduler.schedule(GUILD, "unlock", NOW, target_id=8)
		self.assertEqual(Scheduler.cancel(GUILD, "unlock", target_id=7), 1)
		Scheduler.run_due(NOW)
		drain()
		self.assertEqual([a.target_id for a in self.ran], [8])

	def test_cancelled_while_waiting_in_the_queue(self) :
		action_id = Scheduler.schedule(GUILD, "unlock", NOW)
		Scheduler.run_due(NOW)
		self.assertTrue(Scheduler.cancel_id(action_id))
		drain()
		self.assertEqual(self.ran, [])

	def test_server_removal_takes_its_actions(self) :
		Scheduler.schedule(GUILD, "unlock", NOW + timedelta(days=1))
		ServerTransactions().delete_permanent(GUILD)
		self.assertEqual(Scheduler.pending(GUILD), [])


class TestTask(SchedulerTestCase) :

	def test_every_minute_check_queues_due_actions(self) :
		from tasks.SchedulerTask import SchedulerTask
		self.assertEqual(SchedulerTask.check_due.minutes, 1)
		cog = SchedulerTask.__new__(SchedulerTask)
		Scheduler.schedule(GUILD, "unlock", datetime.now(timezone.utc) - timedelta(seconds=1))
		with self.assertLogs(level=logging.INFO) :
			asyncio.run(cog.check_due.coro(cog))
		drain()
		self.assertEqual(len(self.ran), 1)


if __name__ == "__main__" :
	unittest.main()
