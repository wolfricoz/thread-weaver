"""Tests for the retention runner (classes/support/RetentionPolicy.py) and log rotation (modules/logs.py).

Each feature registers one purge with its own period; the daily task runs them all. Log files must not outlive
the 7 days the privacy policy promises.
"""
import asyncio
import logging
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from classes.support import RetentionPolicy

DAY = 86400


class RunnerTestCase(unittest.TestCase) :

	def setUp(self) :
		self.saved = dict(RetentionPolicy._purges)

	def tearDown(self) :
		RetentionPolicy._purges.clear()
		RetentionPolicy._purges.update(self.saved)


class TestRunner(RunnerTestCase) :

	def test_a_registered_feature_purge_runs_with_its_period(self) :
		calls = []
		RetentionPolicy._purges.clear()
		RetentionPolicy.register("tickets", 90, lambda days : calls.append(days) or 4)
		self.assertEqual(RetentionPolicy.run_all(), {"tickets" : 4})
		self.assertEqual(calls, [90])

	def test_one_failure_doesnt_stop_the_others(self) :
		RetentionPolicy._purges.clear()

		def broken(days) :
			raise RuntimeError("database away")

		RetentionPolicy.register("broken", 10, broken)
		RetentionPolicy.register("fine", 20, lambda days : 1)
		with self.assertLogs(level=logging.ERROR) as logs :
			self.assertEqual(RetentionPolicy.run_all(), {"broken" : None, "fine" : 1})
		self.assertIn("database away", "\n".join(logs.output))

	def test_registering_again_replaces(self) :
		RetentionPolicy._purges.clear()
		RetentionPolicy.register("tickets", 90, lambda days : 1)
		RetentionPolicy.register("tickets", 30, lambda days : 2)
		self.assertEqual([(p.name, p.days) for p in RetentionPolicy.registered()], [("tickets", 30)])

	def test_period_must_be_at_least_a_day(self) :
		with self.assertRaises(ValueError) :
			RetentionPolicy.register("nothing", 0, lambda days : 0)

	def test_todays_purges_are_registered(self) :
		periods = {p.name : p.days for p in RetentionPolicy.registered()}
		self.assertEqual(periods["servers"], 30, "privacy policy: removed servers erased after 30 days")
		self.assertEqual(periods["log files"], 7, "privacy policy: log files deleted after 7 days")
		self.assertEqual(periods["tickets"], 90, "runbook 07: ticket records are deleted 90 days after closing")
		self.assertEqual(periods["moderation cases"], 1095, "3 years after they were opened")
		self.assertEqual(periods["deleted forum posts"], 180, "180 days after the post was deleted")
		self.assertEqual(periods["roles taken by anti-nuke"], 90)
		self.assertEqual(periods["removal requests"], 730, "2 years after they were carried out or cancelled")

	def test_server_purge_goes_through_the_runner(self) :
		with patch.object(RetentionPolicy, "ServerTransactions") as servers :
			servers.return_value.purge_expired.return_value = 3
			results = RetentionPolicy.run_all()
		servers.return_value.purge_expired.assert_called_once_with(30)
		self.assertEqual(results["servers"], 3)

	def test_daily_task_runs_every_purge(self) :
		from database.database import create_bot_database
		create_bot_database()  # importing ServerTasks runs AccessControl(), which reads the staff table
		from tasks import ServerTasks as task_module
		cog = task_module.ServerTasks.__new__(task_module.ServerTasks)
		with patch.object(task_module.RetentionPolicy, "run_all") as run_all :
			asyncio.run(cog.enforce_retention.coro(cog))
		run_all.assert_called_once()


class TestLogFiles(unittest.TestCase) :

	def test_old_dated_files_go_and_the_rest_stay(self) :
		now = time.mktime(time.strptime("12-20-2026 12:00", "%m-%d-%Y %H:%M"))
		names = {
			"log.txt" : True,                    # today's file
			"log.txt.12-19-2026" : True,         # yesterday
			"log.txt.12-13-2026" : True,         # ended under 7 days ago
			"log.txt.12-11-2026" : False,        # ended over 7 days ago
			"log-12-01-2026.txt" : False,        # old naming, before 01-12
			"log-12-18-2026.txt" : True,
			"notes.txt" : True,                  # not a log file
		}
		with tempfile.TemporaryDirectory() as folder :
			for name in names :
				open(os.path.join(folder, name), "w").close()
			removed = RetentionPolicy.purge_log_files(7, log_dir=folder, now=now)
			left = set(os.listdir(folder))
		self.assertEqual(removed, 2)
		self.assertEqual(left, {name for name, keep in names.items() if keep})

	def test_missing_folder(self) :
		self.assertEqual(RetentionPolicy.purge_log_files(7, log_dir="no-such-folder-here"), 0)

	def test_file_handler_rotates_daily_within_seven_days(self) :
		from modules import logs
		with tempfile.TemporaryDirectory() as folder :
			handler = logs.make_file_handler(os.path.join(folder, "log.txt"))
			try :
				self.assertEqual(handler.when, "MIDNIGHT")
				self.assertEqual(handler.backupCount, 6, "today's file plus 6 days: nothing older than 7 days")
				self.assertEqual(handler.suffix, "%m-%d-%Y")
			finally :
				handler.close()


if __name__ == "__main__" :
	unittest.main()
