"""Tests for scheduled locks (classes/utility/LockSchedules.py, /schedule lock, overhaul item 13-4).

go() sets the clock and runs what is booked by then, as the minute task does. The server is test_panic.py's, in
Amsterdam: summer time there starts on Sunday 28 March 2027 and ends on Sunday 31 October 2027.
"""
import unittest
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import discord

from classes.automation.common import Refused
from classes.automod import Engine
from classes.kernel import Modules, Scheduler, ServerTime, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.permissions import Writer
from classes.permissions.Overrides import Override
from classes.safety import Lockdown, Panic
from classes.safety.Lockdown import LOCK, LockdownError, SCHEDULE
from classes.support import ClockTimes
from classes.utility import LockSchedules
from database.database import LockdownSnapshots, LockSchedules as Row, ScheduledActions
from database.transactions.LockScheduleTransactions import LockScheduleTransactions
from modules.Lock import ScheduleCommands
from tests.test_modules.test_lock import LockCase
from tests.test_modules.test_panic import BEFORE, MODS
from tests.test_modules.test_permission_access import (ADMIN, CATEGORY, FORUM, GENERAL, GUILD, MOD, MOD_ROLE, OTHER,
                                                       SEND, SYNCED, VOICE)

AMSTERDAM = ZoneInfo("Europe/Amsterdam")


def local(text: str) -> datetime :
	return datetime.fromisoformat(text).replace(tzinfo=AMSTERDAM).astimezone(timezone.utc)


class TestClockTimes(unittest.TestCase) :

	def test_times(self) :
		for text, expected in {
			"22:00" : time(22), "7:05" : time(7, 5), "7" : time(7), "9:30 pm" : time(21, 30), "12am" : time(0), "12 PM" : time(12),
			"24:00" : time(0), "22.15" : time(22, 15),
			"25:00" : None, "7:60" : None, "13pm" : None, "0am" : None, "noon" : None, "" : None, "24:01" : None, "7:5" : None,
		}.items() :
			with self.subTest(text) :
				self.assertEqual(ClockTimes.parse_time(text), expected)

	def test_days(self) :
		for text, expected in {
			"mon-fri" : {0, 1, 2, 3, 4}, "Sat, Sun" : {5, 6}, "fri - mon" : {4, 5, 6, 0}, "daily" : set(range(7)),
			"weekdays, sunday" : {0, 1, 2, 3, 4, 6}, "tue and thurs" : {1, 3}, "weekend" : {5, 6}, "wed" : {2},
			"t" : None, "mon-" : None, "" : None, "someday" : None, "mon,,tue" : None, "1-5" : None,
		}.items() :
			with self.subTest(text) :
				self.assertEqual(ClockTimes.parse_days(text), expected)

	def test_describe(self) :
		self.assertEqual([ClockTimes.describe_days(days) for days in (range(7), range(5), {6, 5}, {0})],
		                 ["every day", "Monday to Friday", "Sat, Sun", "Monday"])


class ScheduleCase(LockCase) :

	def setUp(self) :
		super().setUp()
		clock = patch.object(LockSchedules, "_now", lambda : self.now)
		clock.start()
		self.addCleanup(clock.stop)
		premium = patch.object(AccessControl(), "premium", [])
		self.premium = premium.start()
		self.addCleanup(premium.stop)
		change = patch("modules.Lock.log_change")
		self.changes = change.start()
		self.addCleanup(change.stop)
		self.now = local("2027-03-24 12:00")  # a Wednesday
		ServerTime.set_zone(GUILD, "Europe/Amsterdam")
		self.schedules = ScheduleCommands(self.bot)
		self.addCleanup(Scheduler._handlers.pop, LockSchedules.CHECK, None)

	def add(self, channel=GENERAL, lock="22:00", unlock="07:00", days=range(7), **messages) -> Row :
		return LockSchedules.add(self.guild, self.server.channel(channel), time.fromisoformat(lock),
		                         time.fromisoformat(unlock), days, **messages)

	async def go(self, when: str | datetime) :
		"""Sets the clock and runs what is due."""
		self.now = local(when) if isinstance(when, str) else when

		async def due() :
			Scheduler.run_due(self.now)

		await self.settled(due())

	def booked(self) -> datetime | None :
		found = Scheduler.pending(GUILD, LockSchedules.CHECK)
		self.assertLessEqual(len(found), 1, "one action per server")
		return found[0].run_at if found else None

	def is_locked(self, channel=GENERAL) -> bool :
		return SCHEDULE in Lockdown.reasons(GUILD).get(channel, ())

	async def restart_at(self, when: str) :
		"""The bot was off, and starts now."""
		self.restart()
		self.now = local(when)
		await self.settled(self.schedules.on_ready())


class TestHours(ScheduleCase) :

	async def test_locks_and_opens_at_the_local_time(self) :
		self.add()
		self.assertEqual(self.booked(), local("2027-03-24 22:00"))
		await self.go("2027-03-24 21:59")
		self.assert_as_before()
		await self.go("2027-03-24 22:00")
		self.assert_locked(GENERAL)
		self.assertEqual(self.booked(), local("2027-03-25 07:00"))
		await self.go("2027-03-25 07:00")
		self.assert_as_before()
		self.assertEqual(self.booked(), local("2027-03-25 22:00"))
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_a_day_is_the_day_it_begins_on(self) :
		self.add(days={4})
		self.assertEqual(self.booked(), local("2027-03-26 22:00"))
		await self.go("2027-03-26 22:00")
		self.assert_locked(GENERAL)
		await self.go("2027-03-27 07:00")
		self.assert_as_before()
		self.assertEqual(self.booked(), local("2027-04-02 22:00"))

	async def test_a_category_as_it_is_that_day(self) :
		self.add(CATEGORY)
		await self.go("2027-03-24 22:00")
		self.assert_locked(CATEGORY, SYNCED)
		self.assertTrue(self.allowed(OTHER, GENERAL).send_messages)
		await self.go("2027-03-25 07:00")
		self.assert_as_before()

	async def test_messages(self) :
		self.add(CATEGORY, lock_message="Good night @everyone", unlock_message="Good morning")
		self.add(SYNCED, lock_message="A second one")
		await self.go("2027-03-24 22:00")
		self.assertEqual(self.posts, [(SYNCED, "Good night @everyone")])
		await self.go("2027-03-25 07:00")
		self.assertEqual(self.posts[1 :], [(SYNCED, "Good morning")])

	async def test_summer_time_begins(self) :
		self.add(lock="22:00", unlock="07:00")
		await self.go("2027-03-27 22:00")
		self.assertEqual(self.booked(), datetime(2027, 3, 28, 5, tzinfo=timezone.utc), "8 hours later, not 9")
		await self.go("2027-03-28 07:00")
		self.assert_as_before()
		self.assertEqual(self.booked(), datetime(2027, 3, 28, 20, tzinfo=timezone.utc))

	async def test_hours_that_the_clock_skips(self) :
		self.now = local("2027-03-27 12:00")
		self.add(lock="02:10", unlock="02:50")
		await self.go(datetime(2027, 3, 28, 1, tzinfo=timezone.utc))
		self.assert_as_before()
		await self.go("2027-03-29 02:10")
		self.assert_locked(GENERAL)

	async def test_summer_time_ends(self) :
		self.now = local("2027-10-30 12:00")
		self.add(lock="22:00", unlock="02:30")
		await self.go("2027-10-30 22:00")
		first = datetime(2027, 10, 31, 0, 30, tzinfo=timezone.utc)
		self.assertEqual(self.booked(), first, "02:30 happens twice: the first")
		await self.go(first)
		self.assert_as_before()
		await self.go(first + timedelta(hours=1))
		self.assert_as_before()
		self.assertEqual(self.booked(), local("2027-10-31 22:00"))

	async def test_a_whole_day(self) :
		self.add(lock="09:00", unlock="09:00", days={5, 6})
		await self.go("2027-04-03 09:00")
		await self.go("2027-04-04 09:00")
		self.assert_locked(GENERAL)
		await self.go("2027-04-05 09:00")
		self.assert_as_before()
		with self.assertRaises(Refused) :
			self.add(lock="09:00", unlock="09:00")

	async def test_another_time_zone(self) :
		self.add()
		self.now = local("2027-03-24 21:30")
		ServerTime.set_zone(GUILD, "Asia/Tokyo")  # 05:30 there
		self.assertEqual(self.booked(), self.now)
		await self.go(self.now)
		self.assert_locked(GENERAL)
		self.assertEqual(self.booked(), datetime(2027, 3, 24, 22, tzinfo=timezone.utc), "07:00 in Tokyo")
		ServerTime.set_zone(GUILD, "Europe/Amsterdam")
		await self.go(self.now)
		self.assert_as_before()
		self.assertEqual(self.booked(), local("2027-03-24 22:00"))

	async def test_a_failing_function_does_not_stop_the_zone_change(self) :
		bad, seen = MagicMock(side_effect=RuntimeError, __module__="x"), []
		with patch.object(ServerTime, "ON_ZONE_CHANGE", [bad, seen.append]), self.assertLogs(level="ERROR") :
			self.assertEqual(ServerTime.set_zone(GUILD, "Asia/Tokyo"), "Asia/Tokyo")
			self.assertIsNone(ServerTime.set_zone(GUILD, "Nowhere"))
		self.assertEqual(seen, [GUILD])


class TestAfterARestart(ScheduleCase) :

	async def test_missed_hours_are_not_replayed(self) :
		self.add(lock_message="Closed", unlock_message="Open")
		await self.restart_at("2027-03-27 12:00")
		self.assert_as_before()
		self.assertEqual(self.posts, [])
		self.assertEqual(self.booked(), local("2027-03-27 22:00"))

	async def test_missed_the_beginning(self) :
		self.add()
		await self.restart_at("2027-03-25 03:00")
		self.assert_locked(GENERAL)
		self.assertEqual(self.booked(), local("2027-03-25 07:00"))

	async def test_missed_the_end(self) :
		self.add()
		await self.go("2027-03-24 22:00")
		await self.restart_at("2027-03-25 12:00")
		self.assert_as_before()

	async def test_stopped_halfway(self) :
		self.add(CATEGORY)
		self.now = local("2027-03-24 22:00")
		with patch.object(Lockdown, "_write", side_effect=KeyboardInterrupt), self.assertRaises(BaseException) :
			await LockSchedules.apply(self.guild)
		self.restart()
		await self.settled(Lockdown.resume(self.guild))
		self.assertTrue(self.allowed(OTHER, SYNCED).send_messages, "Lockdown leaves these to the schedules")
		await self.restart_at("2027-03-24 22:05")
		self.assert_locked(CATEGORY, SYNCED)
		await self.go("2027-03-25 07:00")
		self.assert_as_before()

	async def test_removed_right_before_a_restart(self) :
		"""The schedule is gone but its channel isn't open yet."""
		row = self.add()
		await self.go("2027-03-24 22:00")
		LockSchedules.remove(self.guild, row)
		await self.restart_at("2027-03-24 22:30")
		self.assert_as_before()

	async def test_a_channel_made_in_a_locked_category(self) :
		"""It starts as a copy of the locked category. A restart saves it, but as it is when it's open."""
		for restart in (False, True) :
			with self.subTest(restart=restart) :
				row = self.add(CATEGORY)
				await self.go("2027-03-24 22:00")
				new = discord.utils.time_snowflake(datetime.now(timezone.utc)) + restart
				self.server.add(discord.TextChannel, new, "new", 0, parent=CATEGORY)
				self.server.set(new, self.server.get(CATEGORY) | {MODS : Override(allow=SEND)})
				if restart :
					await self.restart_at("2027-03-24 22:30")
					self.assertTrue(self.is_locked(new))
				await self.go("2027-03-25 07:00")
				self.assertEqual(self.server.get(new), BEFORE[CATEGORY] | {MODS : Override(allow=SEND)})
				self.assertEqual(self.rows(LockdownSnapshots), 0)
				LockSchedules.remove(self.guild, row)
				self.now = local("2027-03-24 12:00")

	async def test_an_outage_is_tried_again(self) :
		self.add()
		self.guild.unavailable = True
		await self.go("2027-03-24 22:00")
		self.assertEqual(self.booked(), local("2027-03-24 22:05"))
		self.assertEqual(self.rows(Row), 1, "its channel isn't deleted")
		self.guild.unavailable = False
		await self.go("2027-03-24 22:05")
		self.assert_locked(GENERAL)
		self.assertEqual(self.booked(), local("2027-03-25 07:00"))

	async def test_failures_are_tried_again_and_then_told(self) :
		self.add()
		with patch.object(Lockdown, "lock", side_effect=LockdownError("no")), self.assertLogs(level="ERROR") :
			await self.go("2027-03-24 22:00")
		self.assertEqual(self.booked(), local("2027-03-24 22:05"))
		failed = SimpleNamespace(failed=[(self.server.channel(GENERAL), "no permission")])
		with patch.object(Lockdown, "lock", AsyncMock(return_value=failed)), \
				patch.object(LockSchedules.LogRouter, "post") as post :
			for _ in range(LockSchedules.MAX_TRIES) :
				await self.go(self.now + timedelta(minutes=5))
		post.assert_called_once()
		self.assertIn(f"I can't lock <#{GENERAL}> (no permission)", post.call_args.args[2].text)
		self.assertEqual(self.booked(), local("2027-03-25 07:00"))

	async def test_it_never_waits_in_the_queue(self) :
		self.add()
		action, = Scheduler.pending(GUILD, LockSchedules.CHECK)
		with patch.object(LockSchedules, "spawn") as spawn :
			await Scheduler._handlers[LockSchedules.CHECK](action)
		spawn.call_args.args[0].close()
		self.assertEqual(Writer._running, set())


class TestTogether(ScheduleCase) :

	async def test_overlapping_schedules(self) :
		self.add(lock="20:00", unlock="23:00")
		self.add(CATEGORY, lock="22:00", unlock="07:00")
		self.add(SYNCED, lock="21:00", unlock="08:00")
		await self.go("2027-03-24 20:00")
		await self.go("2027-03-24 21:00")
		await self.go("2027-03-24 22:00")
		self.assert_locked(GENERAL, SYNCED, CATEGORY)
		await self.go("2027-03-24 23:00")
		self.assertFalse(self.is_locked(GENERAL))
		await self.go("2027-03-25 07:00")
		self.assert_locked(SYNCED)
		self.assertTrue(self.allowed(OTHER, CATEGORY).send_messages)
		await self.go("2027-03-25 08:00")
		self.assert_as_before()

	async def test_locked_by_hand_when_the_hours_end(self) :
		self.add(unlock_message="Open")
		await self.go("2027-03-24 22:00")
		text = await self.ask("lock")
		self.assertIn("was closed already: it's locked by a schedule", text)
		await self.go("2027-03-25 07:00")
		self.assert_locked(GENERAL)
		self.assertEqual(self.posts, [])
		self.assertEqual(Lockdown.reasons(GUILD), {GENERAL : {LOCK}})
		await self.ask("unlock")
		self.assert_as_before()

	async def test_panic_mode_when_the_hours_end(self) :
		self.add()
		await self.go("2027-03-24 22:00")
		await self.settled(Panic.on(self.guild, ADMIN))
		await self.go("2027-03-25 07:00")
		self.assert_locked(GENERAL)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_unlocked_by_hand_until_the_next_hours(self) :
		self.add(CATEGORY)
		await self.go("2027-03-24 22:00")
		text = await self.ask("unlock", SYNCED)
		self.assertIn(f"🔓 <#{SYNCED}> is open again.\nIts schedule locks it again <t:"
		              f"{int(local('2027-03-25 22:00').timestamp())}:f>.", text)
		self.assertTrue(self.allowed(OTHER, SYNCED).send_messages)
		await self.restart_at("2027-03-25 01:00")
		self.assertTrue(self.allowed(OTHER, SYNCED).send_messages, "also after a restart")
		self.assert_locked(CATEGORY)
		await self.go("2027-03-25 07:00")
		self.assert_as_before()
		await self.go("2027-03-25 22:00")
		self.assert_locked(CATEGORY, SYNCED)

	async def test_unlocking_opens_both_kinds(self) :
		self.add()
		await self.ask("lock", duration="1h")
		await self.go("2027-03-24 22:00")
		self.assertIn("is open again", await self.ask("unlock"))
		self.assert_as_before()
		self.assertEqual(self.ends(), {})

	async def test_an_unlock_that_changed_nothing_is_not_remembered(self) :
		self.add()
		await self.go("2027-03-24 22:00")
		with patch.object(Lockdown, "unlock", side_effect=LockdownError("Not now.")) :
			self.assertEqual(await self.ask("unlock"), "❌ Not now.")
		await self.settled(LockSchedules.apply(self.guild))
		self.assert_locked(GENERAL)

	async def test_a_deleted_channel(self) :
		self.add()
		self.add(VOICE)
		await self.go("2027-03-24 22:00")
		self.guild._remove_channel(self.server.channel(GENERAL))
		await self.go("2027-03-25 07:00")
		self.assertEqual([row.channel_id for row in LockSchedules.for_guild(self.guild)], [VOICE])
		self.assertEqual(self.rows(LockdownSnapshots), 0)
		self.guild._remove_channel(self.server.channel(VOICE))
		await self.go("2027-03-25 22:00")
		self.assertEqual((self.rows(Row), self.rows(ScheduledActions)), (0, 1))
		await self.go("2027-03-26 07:00")
		self.assertIsNone(self.booked())

	async def test_the_module_is_switched_off(self) :
		self.add()
		await self.go("2027-03-24 22:00")
		Modules.set_enabled(GUILD, Modules.UTILITY, False)
		await self.go("2027-03-25 01:00")
		self.assert_locked(GENERAL)
		await self.go("2027-03-25 07:00")
		self.assert_as_before()
		await self.go("2027-03-25 22:00")
		self.assert_as_before()
		Modules.set_enabled(GUILD, Modules.UTILITY, True)
		await self.go("2027-03-26 22:00")
		self.assert_locked(GENERAL)


class TestPremium(ScheduleCase) :

	async def test_three_are_free(self) :
		for channel in (GENERAL, VOICE, FORUM) :
			self.add(channel)
		with self.assertRaisesRegex(Refused, "3 scheduled locks") :
			self.add(CATEGORY)
		self.premium.append(GUILD)
		self.add(CATEGORY)
		self.premium.clear()
		await self.go("2027-03-24 22:00")
		self.assert_locked(GENERAL, VOICE, FORUM)
		self.assertFalse(self.is_locked(CATEGORY), "it's stored, but doesn't work")
		self.assertIn("paused: this needs premium", await self.run_schedule("list_schedules"))
		self.premium.append(GUILD)
		await self.go("2027-03-25 07:00")
		await self.go("2027-03-25 22:00")
		self.assert_locked(CATEGORY)

	async def run_schedule(self, name, *args, user_id=ADMIN, **options) -> str :
		interaction = self.interaction(user_id)
		command = getattr(self.schedules, name)
		self.assertTrue(await command._check_can_run(interaction))
		await self.settled(command.callback(self.schedules, interaction, *args, **options))
		return interaction.replies[-1]


class TestCommands(TestPremium) :
	test_three_are_free = None

	async def test_add(self) :
		text = await self.run_schedule("add", "22:00", "7:00", self.server.channel(GENERAL), days="mon-fri")
		self.assertEqual(text, f"<#{GENERAL}> locks Monday to Friday from 22:00 to 07:00 (Europe/Amsterdam).\nThe first time is "
		                       f"<t:{int(local('2027-03-24 22:00').timestamp())}:f>.")
		self.assertEqual(self.changes.call_args.args[2], f"<#{GENERAL}> Monday to Friday from 22:00 to 07:00")
		self.assert_as_before()

	async def test_add_during_its_hours(self) :
		text = await self.run_schedule("add", "11:00", "1 pm", self.server.channel(GENERAL))
		self.assertIn("Those hours are now, so it started right away.", text)
		self.assert_locked(GENERAL)
		self.assertIn("(now)", await self.run_schedule("list_schedules"))
		row, = LockSchedules.for_guild(self.guild)
		self.assertIn("is removed.", await self.run_schedule("remove", str(row.id)))
		self.assert_as_before()
		self.assertIsNone(self.booked())
		self.assertIn("no such", await self.run_schedule("remove", str(row.id)))
		self.assertIn("There are no scheduled locks", await self.run_schedule("list_schedules"))

	async def test_what_is_refused(self) :
		channel = self.server.channel(GENERAL)
		self.assertIn("that time", await self.run_schedule("add", "25:00", "7:00", channel))
		self.assertIn("those days", await self.run_schedule("add", "22:00", "7:00", channel, days="someday"))
		self.assertIn("forever", await self.run_schedule("add", "7:00", "7:00", channel))
		with patch.object(Engine, "text_problem", AsyncMock(return_value="It has a word.")) :
			interaction = self.interaction()
			await self.schedules.add.callback(self.schedules, interaction, "22:00", "7:00", channel, unlock_message="bad")
		self.assertIn("it has a word.", interaction.replies[0])
		self.assertEqual(self.rows(Row), 0)

	async def test_who(self) :
		StaffScopes.StaffScopeTransactions().set_role(GUILD, MOD_ROLE, StaffScopes.MODERATOR, StaffScopes.LOCK_CHANNELS,
		                                              f"{GENERAL},{SYNCED}")
		StaffScopes.clear_cache()
		mine, other = self.add(SYNCED), self.add(CATEGORY)
		self.assertIn("You can't lock", await self.run_schedule("add", "22:00", "7:00", self.server.channel(CATEGORY), user_id=MOD))
		self.assertIn("You can't lock", await self.run_schedule("remove", str(other.id), user_id=MOD))
		self.assertEqual(len(LockSchedules.for_guild(self.guild)), 2)
		self.assertNotIn(f"<#{CATEGORY}>", await self.run_schedule("list_schedules", user_id=MOD))
		choices = await self.schedules._schedules(self.interaction(MOD), "every")
		self.assertEqual([choice.value for choice in choices], [str(mine.id)])
		self.assertIn("22:00 to 07:00", choices[0].name)

	async def test_no_two_at_once(self) :
		"""Two checks at the same moment lock once, and post one message."""
		self.add(lock_message="Closed")
		self.now = local("2027-03-24 22:00")
		await self.settled(LockSchedules.apply(self.guild), LockSchedules.apply(self.guild))
		self.assertEqual(self.posts, [(GENERAL, "Closed")])

	async def test_the_answer_says_when_i_cannot_lock_it(self) :
		with patch.object(Lockdown, "problems", return_value=[(self.server.channel(GENERAL), "no permission")]) :
			text = await self.run_schedule("add", "22:00", "7:00", self.server.channel(GENERAL))
		self.assertIn(f"❌ At this moment I can't lock <#{GENERAL}>: no permission.", text)


if __name__ == "__main__" :
	unittest.main()
