"""Tests for the server's time zone (classes/kernel/ServerTime.py, /config timezone, overhaul item 13-3).

Clock times follow the server's zone across both daylight saving changes, on real dates in Europe/Amsterdam:
02:00 became 03:00 on 2026-03-29, and 03:00 became 02:00 on 2026-10-25.
"""
import asyncio
import os
import unittest
import zoneinfo
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytz

from classes.kernel import ServerTime
from classes.kernel.ConfigData import ConfigData
from database.database import create_bot_database, drop_bot_database
from database.transactions.ServerTransactions import ServerTransactions
from modules.Config import Config

if not zoneinfo.available_timezones() :
	# Windows has no zone data of its own. Without the tzdata package (requirements.txt), use pytz's copy of it.
	zoneinfo.reset_tzpath([os.path.join(os.path.dirname(pytz.__file__), "zoneinfo")])
	ServerTime.names.cache_clear()

GUILD, OTHER = 1301, 1302
AMSTERDAM = zoneinfo.ZoneInfo("Europe/Amsterdam")


def utc(*parts) :
	return datetime(*parts, tzinfo=timezone.utc)


def after(moment, hour, minute=0, days=ServerTime.EVERY_DAY, zone=AMSTERDAM) :
	return ServerTime.next_in_zone(zone, time(hour, minute), days, moment)


class TestClockTimes(unittest.TestCase) :

	def test_later_today_or_tomorrow(self) :
		self.assertEqual(after(utc(2026, 1, 10, 7, 59), 9), utc(2026, 1, 10, 8))
		self.assertEqual(after(utc(2026, 1, 10, 8), 9), utc(2026, 1, 11, 8), "not the moment itself again")

	def test_the_day_is_the_servers_day(self) :
		# 23:30 UTC on Saturday is already Sunday in Amsterdam.
		self.assertEqual(after(utc(2026, 1, 10, 23, 30), 1), utc(2026, 1, 11, 0))
		self.assertEqual(after(utc(2026, 1, 10, 23, 30), 1, days={6}), utc(2026, 1, 11, 0))

	def test_days_of_the_week(self) :
		monday = utc(2026, 1, 12, 8)
		self.assertEqual(after(utc(2026, 1, 7, 12), 9, days={0}), monday)
		self.assertEqual(after(monday, 9, days={0}), monday + timedelta(days=7))
		self.assertEqual(after(monday, 9, days=[0, 2]), utc(2026, 1, 14, 8))
		with self.assertRaises(ValueError) :
			after(monday, 9, days=())

	def test_nine_o_clock_stays_nine_o_clock(self) :
		self.assertEqual(after(utc(2026, 3, 28, 8), 9), utc(2026, 3, 29, 7))
		self.assertEqual(after(utc(2026, 10, 24, 7), 9), utc(2026, 10, 25, 8))
		self.assertEqual(after(utc(2026, 3, 23, 8), 9, days={0}), utc(2026, 3, 30, 7), "the weekly digest")

	def test_a_time_that_doesnt_exist_is_when_the_clock_jumps(self) :
		jump = utc(2026, 3, 29, 1)
		start = utc(2026, 3, 28, 12)
		self.assertEqual([after(start, 2), after(start, 2, 30), after(start, 2, 59), after(start, 3)], [jump] * 4)
		self.assertEqual(after(start, 1, 59), jump - timedelta(minutes=1))
		self.assertEqual(after(start, 3, 1), jump + timedelta(minutes=1))
		self.assertEqual(after(jump, 2, 30), utc(2026, 3, 30, 0, 30), "once that day")

	def test_a_time_that_happens_twice_runs_the_first_time_only(self) :
		first = utc(2026, 10, 25, 0, 30)
		self.assertEqual(after(utc(2026, 10, 24, 12), 2, 30), first)
		self.assertEqual(after(first, 2, 30), utc(2026, 10, 26, 1, 30))
		self.assertEqual(after(first + timedelta(minutes=45), 2, 30), utc(2026, 10, 26, 1, 30))

	def test_a_year_of_nights_never_skips_or_swaps(self) :
		"""A lock at 02:30 and an unlock at 03:15, booked one after the other like the scheduled locks will."""
		moment, seen = utc(2026, 1, 1), []
		while moment < utc(2027, 1, 1) :
			lock = after(moment, 2, 30)
			moment = after(lock, 3, 15)
			self.assertLess(moment - lock, timedelta(hours=2))
			seen.append(moment.astimezone(AMSTERDAM).date())
		self.assertEqual(len(seen), len(set(seen)))
		self.assertEqual(len(seen), 366)
		self.assertEqual((seen[-1] - seen[0]).days, 365)

	def test_other_kinds_of_clock_changes(self) :
		# Lord Howe Island moves half an hour: 02:00 became 02:30 on 2026-10-04 (15:30 UTC the day before).
		howe = zoneinfo.ZoneInfo("Australia/Lord_Howe")
		self.assertEqual(after(utc(2026, 10, 3, 12), 2, 10, zone=howe), utc(2026, 10, 3, 15, 30))
		self.assertEqual(after(utc(2026, 3, 28, 12), 2, 30, zone=timezone.utc), utc(2026, 3, 29, 2, 30))

	def test_a_time_without_a_zone_is_utc(self) :
		self.assertEqual(after(datetime(2026, 1, 10, 7), 9), utc(2026, 1, 10, 8))
		self.assertGreater(ServerTime.next_in_zone(AMSTERDAM, time(9)), datetime.now(timezone.utc))


class ZoneTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		for guild in (GUILD, OTHER) :
			ServerTransactions().add(guild, "owner", "Server", 1, "")
			ConfigData().data.pop(str(guild), None)

	def tearDown(self) :
		for guild in (GUILD, OTHER) :
			ConfigData().data.pop(str(guild), None)
		drop_bot_database()


class TestServerZone(ZoneTestCase) :

	def test_utc_until_set_and_per_server(self) :
		self.assertEqual(ServerTime.zone(GUILD), timezone.utc)
		self.assertEqual(ServerTime.set_zone(GUILD, "Europe/Amsterdam"), "Europe/Amsterdam")
		ConfigData().load_guild(GUILD)  # as after a restart
		start = utc(2026, 7, 1)
		self.assertEqual(ServerTime.next_time(GUILD, time(9), after=start), utc(2026, 7, 1, 7))
		self.assertEqual(ServerTime.next_time(OTHER, time(9), after=start), utc(2026, 7, 1, 9))
		self.assertEqual(ServerTime.set_zone(GUILD, "utc"), "UTC")
		self.assertEqual(ServerTime.zone(GUILD), timezone.utc)

	def test_a_saved_zone_this_machine_doesnt_know(self) :
		for bad in ("Europe/Atlantis", "../etc/passwd") :
			ConfigData().add_key(GUILD, "TIMEZONE", bad, overwrite=True)
			with self.assertLogs(level="WARNING") :
				self.assertEqual(ServerTime.zone(GUILD), timezone.utc)

	def test_finding_a_zone(self) :
		self.assertEqual(ServerTime.find("europe/amsterdam"), "Europe/Amsterdam")
		self.assertEqual(ServerTime.find(" new york "), "America/New_York")
		for unknown in ("", "Atlantis", "EST", "Etc/GMT+2") :
			self.assertIsNone(ServerTime.find(unknown), unknown)
		self.assertIn("Europe/Amsterdam", ServerTime.search("amster"))
		self.assertEqual(len(ServerTime.search("")), 25)

	def test_no_zone_data_installed(self) :
		self.addCleanup(ServerTime.names.cache_clear)
		ServerTime.names.cache_clear()
		with patch.object(ServerTime.zoneinfo, "available_timezones", return_value=set()), self.assertLogs(level="ERROR") :
			self.assertEqual(ServerTime.names(), ("UTC",))


class TestCommand(ZoneTestCase) :

	def call(self, zone=None) :
		inter = MagicMock(guild=SimpleNamespace(id=GUILD), user=SimpleNamespace(mention="<@2>"))
		inter.response.send_message = AsyncMock()
		with patch("modules.Config.Queue") as queue :
			asyncio.run(Config.timezone.callback(Config(None), inter, zone))
		self.logged = queue.return_value.add.call_count
		for job in queue.return_value.add.call_args_list :
			job.args[0].close()
		self.assertTrue(inter.response.send_message.call_args.kwargs["ephemeral"])
		return inter.response.send_message.call_args.args[0]

	def test_set_and_show(self) :
		self.assertIn("**UTC**", self.call())
		self.assertEqual(self.logged, 0)
		self.assertIn("now **Europe/Amsterdam**", self.call("amsterdam"))
		self.assertEqual(self.logged, 1)
		self.assertIn(f"{datetime.now(AMSTERDAM):%H:}", self.call())

	def test_unknown_zone_changes_nothing(self) :
		self.call("Europe/Amsterdam")
		self.assertIn("don't know that time zone", self.call("Atlantis"))
		self.assertEqual(self.logged, 0)
		self.assertEqual(ServerTime.zone_name(GUILD), "Europe/Amsterdam")

	def test_needs_manage_server_and_offers_a_menu(self) :
		self.assertTrue(Config.timezone.checks)
		choices = asyncio.run(Config(None).zone_menu(None, "amsterdam"))
		self.assertEqual([c.value for c in choices], ["Europe/Amsterdam"])


if __name__ == "__main__" :
	unittest.main()
