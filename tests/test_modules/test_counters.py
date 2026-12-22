"""Tests for the daily counters (classes/analytics/Counters.py, tasks/AnalyticsTask.py, overhaul item 09-1).

Counts from many events end up as one row per server, day, metric and dimension; nothing is lost or counted twice when
a write fails; and rows go after 2 years.
"""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import discord
from discord.ext import commands
from sqlalchemy.exc import OperationalError

from classes.analytics import Counters
from classes.analytics.Counters import Metric, bump
from classes.support import RetentionPolicy
from database.database import DailyCounters, create_bot_database, drop_bot_database
from database.transactions.CounterTransactions import CounterTransactions
from database.transactions.ServerTransactions import ServerTransactions
from tasks.AnalyticsTask import AnalyticsTask

HERE, THERE, UNKNOWN = 1901, 1902, 1903
DAY = date(2026, 12, 21)


class CounterCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		for server in (HERE, THERE) :
			ServerTransactions().add(server, "owner", "Counting", 10, None)
		Counters.reset()
		self.today = patch.object(Counters, "_today", return_value=DAY)
		self.addCleanup(self.today.stop)
		self.today.start()

	def tearDown(self) :
		Counters.reset()
		drop_bot_database()

	def set_day(self, day: date) -> None :
		Counters._today.return_value = day

	def stored(self, server: int = HERE) -> dict :
		return {(row.day, row.metric, row.dimension) : row.value
		        for row in CounterTransactions().for_server(server, date.min, date.max)}


class TestTotals(CounterCase) :

	async def test_many_events(self) :
		for number in range(100) :
			bump(HERE, Metric.JOINS)
			bump(HERE, Metric.MESSAGES, 10 + number % 2)
		bump(THERE, Metric.JOINS)
		self.assertEqual(self.stored(), {}, "nothing is written per event")
		self.assertEqual(Counters.flush(), 4)
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 100, (DAY, "messages", "10") : 50, (DAY, "messages", "11") : 50})
		self.assertEqual(self.stored(THERE), {(DAY, "joins", "") : 1})

	async def test_later_writes_add_to_the_row(self) :
		for _ in range(3) :
			bump(HERE, Metric.JOINS)
			bump(HERE, Metric.MESSAGE_HOURS, 0)
			Counters.flush()
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 3, (DAY, "message_hours", "0") : 3})
		self.assertEqual(Counters.flush(), 0, "nothing is written twice")
		self.assertEqual(self.stored()[(DAY, "joins", "")], 3)

	async def test_a_count_belongs_to_the_day_it_happened(self) :
		bump(HERE, Metric.JOINS)
		self.set_day(DAY + timedelta(days=1))
		bump(HERE, Metric.JOINS)
		Counters.flush()
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 1, (DAY + timedelta(days=1), "joins", "") : 1})

	async def test_days_are_in_utc(self) :
		self.today.stop()
		with patch.object(Counters, "datetime") as clock :
			Counters._today()
		clock.now.assert_called_once_with(timezone.utc)

	async def test_reading_a_period(self) :
		for days in range(4) :
			self.set_day(DAY + timedelta(days=days))
			bump(HERE, Metric.JOINS)
		Counters.flush()
		found = CounterTransactions().for_server(HERE, DAY + timedelta(days=1), DAY + timedelta(days=2))
		self.assertEqual([row.day for row in found], [DAY + timedelta(days=1), DAY + timedelta(days=2)])

	async def test_no_member_ids(self) :
		self.assertEqual({column.name for column in DailyCounters.__table__.columns},
		                 {"id", "server_id", "day", "metric", "dimension", "value"})


class TestFailures(CounterCase) :

	async def test_bump_never_raises(self) :
		with self.assertLogs(level="ERROR") as logs :
			bump(HERE, "typo")
			bump(None, Metric.JOINS)
			bump(HERE, Metric.MESSAGES, "general")
		self.assertEqual(len(logs.output), 3)
		self.assertEqual(Counters.flush(), 0)

	async def test_a_failed_write_loses_nothing_and_counts_nothing_twice(self) :
		bump(HERE, Metric.JOINS)
		Counters.flush()
		bump(HERE, Metric.JOINS)
		bump(THERE, Metric.JOINS)
		# The database goes away at the last moment, when the rows were already sent.
		with patch("sqlalchemy.orm.session.SessionTransaction.commit",
		           side_effect=OperationalError("x", {}, Exception("gone"))) :
			with self.assertRaises(OperationalError) :
				Counters.flush()
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 1}, "the rows that were sent are taken back")
		bump(HERE, Metric.JOINS)
		Counters.flush()
		self.assertEqual((self.stored(), self.stored(THERE)), ({(DAY, "joins", "") : 3}, {(DAY, "joins", "") : 1}))

	async def test_the_task_goes_on_after_a_failed_write(self) :
		bump(HERE, Metric.JOINS)
		with patch.object(CounterTransactions, "add", side_effect=OperationalError("x", {}, Exception("gone"))), \
				self.assertLogs(level="ERROR") :
			AnalyticsTask._write()
		AnalyticsTask._write()
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 1})

	async def test_a_server_without_a_row_waits_and_does_not_block_the_others(self) :
		bump(UNKNOWN, Metric.JOINS)
		bump(HERE, Metric.JOINS)
		self.assertEqual(Counters.flush(), 1)
		ServerTransactions().add(UNKNOWN, "owner", "Just joined", 10, None)
		self.assertEqual(Counters.flush(), 1)
		self.assertEqual((self.stored(), self.stored(UNKNOWN)), ({(DAY, "joins", "") : 1}, {(DAY, "joins", "") : 1}))

	async def test_a_server_that_never_gets_a_row_is_dropped(self) :
		bump(UNKNOWN, Metric.JOINS)
		Counters.flush()
		self.set_day(DAY + timedelta(days=2))
		Counters.flush()
		self.assertEqual(Counters._buffer, {})


class TestTask(CounterCase) :

	async def test_written_when_the_bot_stops(self) :
		"""The real way: closing the bot unloads the cogs."""
		bot = commands.Bot(command_prefix="x", intents=discord.Intents.none())
		await bot.add_cog(AnalyticsTask(bot))
		bump(HERE, Metric.JOINS)
		self.assertEqual(self.stored(), {})
		await bot.close()
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 1})

	async def test_written_every_minute(self) :
		self.assertEqual(AnalyticsTask.write_counters.minutes, 1)
		bump(HERE, Metric.JOINS)
		await AnalyticsTask.write_counters.coro(AnalyticsTask.__new__(AnalyticsTask))
		self.assertEqual(self.stored(), {(DAY, "joins", "") : 1})


class TestRetention(CounterCase) :

	async def test_gone_after_two_years(self) :
		today = datetime.now(timezone.utc).date()
		for age in (0, 730, 731, 900) :
			self.set_day(today - timedelta(days=age))
			bump(HERE, Metric.JOINS)
		Counters.flush()
		purge = next(p for p in RetentionPolicy.registered() if p.name == "daily counters")
		self.assertEqual(purge.days, 730)
		self.assertEqual(purge.run(purge.days), 2)
		self.assertEqual([day for day, _, _ in self.stored()], [today - timedelta(days=730), today])

	async def test_gone_with_the_server(self) :
		bump(HERE, Metric.JOINS)
		Counters.flush()
		ServerTransactions().delete_permanent(HERE)
		self.assertEqual(self.stored(), {})


if __name__ == "__main__" :
	unittest.main()
