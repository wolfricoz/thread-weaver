"""Tests for the task queue (classes/kernel/Queue.py) and its watchdog (tasks/QueueTask.py).

The queue is AgeVerifier's; these tests pin the behaviour this bot relies on: priority order, the queue is always
handed back (errors, cancellation, time-outs), permission failures reach the permission notice, and the watchdog
frees a wedged queue. The fastlane (01-8) starts urgent tasks beside the queue, at most three at once.
"""
import asyncio
import logging
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.kernel import Queue as queue_module
from classes.kernel.ConfigData import KeyNotFound
from classes.kernel.Queue import FASTLANE_LIMIT, Queue, describe_task


def run(coro) :
	return asyncio.run(coro)


class QueueTestCase(unittest.TestCase) :

	def setUp(self) :
		Queue().clear()

	def tearDown(self) :
		Queue().clear()


class TestOrder(QueueTestCase) :

	def test_high_then_normal_then_low(self) :
		done = []
		for name, priority in (("low", 0), ("normal", 1), ("high", 2), ("unknown", 7)) :
			Queue().add(lambda n=name : done.append(n), priority)

		async def drain() :
			while not Queue().empty() :
				await Queue().start()

		run(drain())
		self.assertEqual(done, ["high", "normal", "unknown", "low"], "an unknown priority counts as normal")

	def test_export_counts_tasks_by_name_and_priority(self) :
		async def send_message() :
			pass

		tasks = [send_message(), send_message(), send_message()]
		Queue().add(tasks[0], 2)
		Queue().add(tasks[1], 2)
		Queue().add(tasks[2], 0)
		self.assertEqual(Queue().export_queue(), {"send_message (high)" : 2, "send_message (low)" : 1})
		for task in tasks :
			task.close()


class TestHandBack(QueueTestCase) :

	def assert_released(self) :
		self.assertTrue(Queue().task_finished)
		self.assertIsNone(Queue().task_started_at)

	def test_error_is_logged_and_the_queue_released(self) :
		async def broken() :
			raise ValueError("boom")

		Queue().add(broken())
		with self.assertLogs(level=logging.ERROR) as logs :
			run(Queue().start())
		self.assertIn("boom", "\n".join(logs.output))
		self.assert_released()

	def test_cancellation_still_releases_the_queue(self) :
		# CancelledError is not an Exception; before AgeVerifier's fix it left task_finished False forever.
		async def cancelled() :
			raise asyncio.CancelledError()

		Queue().add(cancelled())
		with self.assertRaises(asyncio.CancelledError) :
			run(Queue().start())
		self.assert_released()

	def test_slow_task_times_out(self) :
		async def slow() :
			await asyncio.sleep(5)

		Queue().add(slow())
		with patch.object(queue_module, "TASK_TIMEOUT", 0.05), self.assertLogs(level=logging.ERROR) as logs :
			run(Queue().start())
		self.assertIn("cancelled", "\n".join(logs.output))
		self.assert_released()

	def test_missing_config_key_is_a_warning(self) :
		async def needs_key() :
			raise KeyNotFound("LOG_CHANNEL")

		Queue().add(needs_key())
		with self.assertLogs(level=logging.WARNING) as logs :
			run(Queue().start())
		self.assertTrue(all(line.startswith("WARNING") for line in logs.output), logs.output)
		self.assert_released()


class TestPermissionNotice(QueueTestCase) :

	def forbidden(self) :
		return discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Missing Access")

	def test_forbidden_send_reports_the_channel(self) :
		guild = SimpleNamespace(id=1, name="guild")
		channel = SimpleNamespace(guild=guild, id=2)
		error = self.forbidden()

		async def send_message(channel, text) :
			raise error

		notice = SimpleNamespace(notify=AsyncMock())
		Queue().add(send_message(channel, "hi"))
		with patch.object(queue_module, "check_missing_channel_permissions", return_value=["send_messages"]), \
				patch("classes.support.PermissionNotice.PermissionNotice", return_value=notice), \
				self.assertLogs(level=logging.WARNING) :
			run(Queue().start())
		notice.notify.assert_awaited_once_with(guild, ["send_messages"], channel=channel, source="event")

	def test_failed_dm_sends_no_notice(self) :
		member = MagicMock(spec=discord.Member)
		error = self.forbidden()

		async def send_message(channel, text) :
			raise error

		notice = SimpleNamespace(notify=AsyncMock())
		Queue().add(send_message(member, "hi"))
		with patch("classes.support.PermissionNotice.PermissionNotice", return_value=notice), \
				self.assertLogs(level=logging.WARNING) :
			run(Queue().start())
		notice.notify.assert_not_awaited()


class TestFastlane(QueueTestCase) :

	def test_runs_while_a_long_queued_task_is_running(self) :
		order = []

		async def scenario() :
			release = asyncio.Event()

			async def long_task() :
				order.append("long started")
				await release.wait()
				order.append("long finished")

			async def urgent() :
				order.append("urgent")

			Queue().add(long_task())
			queue_run = asyncio.create_task(Queue().start())
			await asyncio.sleep(0)
			self.assertFalse(Queue().task_finished, "the long task holds the queue")
			await asyncio.wait_for(Queue().fastlane(urgent()), timeout=1)
			release.set()
			await queue_run

		run(scenario())
		self.assertEqual(order, ["long started", "urgent", "long finished"])

	def test_never_more_than_the_limit_at_once(self) :
		peak = []

		async def scenario() :
			release = asyncio.Event()

			async def urgent() :
				peak.append(Queue().fastlane_active)
				await release.wait()

			started = [Queue().fastlane(urgent()) for _ in range(FASTLANE_LIMIT + 2)]
			for _ in range(5) :
				await asyncio.sleep(0)
			self.assertEqual(Queue().fastlane_active, FASTLANE_LIMIT)
			release.set()
			await asyncio.wait_for(asyncio.gather(*started), timeout=1)

		run(scenario())
		self.assertEqual(FASTLANE_LIMIT, 3)
		self.assertEqual(len(peak), FASTLANE_LIMIT + 2, "the waiting tasks still ran")
		self.assertLessEqual(max(peak), FASTLANE_LIMIT)
		self.assertEqual(Queue().fastlane_active, 0)
		self.assertEqual(Queue().fastlane_running, set())

	def test_errors_are_handled_like_queued_tasks(self) :
		async def broken() :
			raise ValueError("boom")

		async def scenario() :
			await Queue().fastlane(broken())

		with self.assertLogs(level=logging.ERROR) as logs :
			run(scenario())
		self.assertIn("boom", "\n".join(logs.output))
		self.assertEqual(Queue().fastlane_active, 0)

	def test_queue_is_untouched(self) :
		async def urgent() :
			pass

		async def scenario() :
			await Queue().fastlane(urgent())

		run(scenario())
		self.assertTrue(Queue().empty())
		self.assertTrue(Queue().task_finished)


class TestDescribeTask(unittest.TestCase) :

	def test_arguments_only_when_asked(self) :
		async def send_message(channel, text) :
			pass

		task = send_message("#general", "secret text")
		self.assertNotIn("secret text", describe_task(task))
		self.assertIn("text='secret text'", describe_task(task, include_args=True))
		task.close()


class TestWatchdog(QueueTestCase) :

	def make_cog(self) :
		# Importing the cog runs AccessControl() for /restart_queue's check, which reads the staff table.
		from database.database import create_bot_database
		create_bot_database()
		from tasks.QueueTask import QueueTask
		cog = QueueTask.__new__(QueueTask)
		cog.queue = MagicMock(is_running=MagicMock(return_value=True))
		cog.display_status = MagicMock(is_running=MagicMock(return_value=True))
		return cog

	def test_frees_a_wedged_queue(self) :
		cog = self.make_cog()
		from tasks.QueueTask import STUCK_AFTER
		Queue().task_finished = False
		Queue().task_started_at = time.monotonic() - STUCK_AFTER - 1
		with self.assertLogs(level=logging.ERROR) :
			run(cog.watchdog.coro(cog))
		self.assertTrue(Queue().task_finished)
		self.assertIsNone(Queue().task_started_at)

	def test_restarts_a_stopped_loop(self) :
		cog = self.make_cog()
		cog.queue.is_running.return_value = False
		with self.assertLogs(level=logging.ERROR) :
			run(cog.watchdog.coro(cog))
		cog.queue.start.assert_called_once()

	def test_leaves_a_healthy_queue_alone(self) :
		cog = self.make_cog()
		Queue().task_finished = False
		Queue().task_started_at = time.monotonic()
		run(cog.watchdog.coro(cog))
		self.assertFalse(Queue().task_finished)
		cog.queue.start.assert_not_called()


if __name__ == "__main__" :
	unittest.main()
