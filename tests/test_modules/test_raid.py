"""Tests for raid detection (classes/safety/RaidDetection.py, listeners/RaidMessages.py, /raid, overhaul item 03-10).

A burst of joins or messages starts it and normal traffic doesn't; new members who write are timed out once, others never;
it ends after a quiet period, by hand and after a restart, and the channels are as they were.
"""
import asyncio
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from classes.kernel import Modules, Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.moderation import Cases
from classes.moderation.Cases import CaseRefused
from classes.permissions.Overrides import bits
from classes.safety import Lockdown, Panic, RaidDetection
from classes.safety.Lockdown import INVITES_DISABLED, LockdownError
from data.enums.Cases import CaseSource, CaseType
from database.transactions.DatabaseTransactions import DatabaseTransactions
from listeners import MemberJoins as joins_listener
from listeners.RaidMessages import RaidMessages
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_panic as base
from tests.test_modules.test_permission_access import (ADMIN, ADMINS, GENERAL, GUILD, MEMBERS, MOD, OTHER, OWNER,
                                                       VOICE)

NEW = 700  # members who join in the tests: 700, 701, …


class RaidCase(base.SafetyCase) :
	"""A server with raid detection on, and #general to lock. Time only passes when a test says so."""

	def setUp(self) :
		super().setUp()
		RaidDetection.reset()
		self.addCleanup(RaidDetection.reset)
		self.addCleanup(Scheduler._handlers.pop, RaidDetection.END, None)
		self.setting(ConfigMapping.RAID_ENABLED, "ENABLED")
		self.setting(ConfigMapping.RAID_CHANNELS, GENERAL)
		self.now = time.monotonic()
		clock = patch.object(RaidDetection, "time", SimpleNamespace(monotonic=lambda : self.now))
		clock.start()
		self.addCleanup(clock.stop)
		cases = patch.object(RaidDetection, "queue_case", AsyncMock())
		self.cases = cases.start()
		self.addCleanup(cases.stop)

	def setting(self, key, value) :
		ConfigData().add_key(GUILD, key, str(value), overwrite=True)

	def add(self, user_id, joined=None, roles=()) :
		self.server.add_member(user_id, list(roles))
		member = self.member(user_id)
		member.joined_at = joined or datetime.now(timezone.utc)
		return member

	async def joins(self, count, apart=0.0, first=NEW) :
		"""Members join, some seconds apart."""
		for i in range(count) :
			self.now += apart
			await joins_listener.MemberJoins(None).on_member_join(self.add(first + i))
		await self.settled(asyncio.sleep(0))

	async def writes(self, *user_ids, webhook=None) :
		for user_id in user_ids :
			member = self.member(user_id)
			await RaidMessages(None).on_message(SimpleNamespace(guild=self.guild, author=member, webhook_id=webhook))
		await self.settled(asyncio.sleep(0))

	def raid(self) -> bool :
		return RaidDetection.is_going_on(GUILD)

	def assert_protected(self) :
		self.assertTrue(self.raid())
		self.assert_locked(GENERAL)
		self.assertTrue(self.allowed(OTHER, VOICE).speak, "only the chosen channels")
		self.assertIn(INVITES_DISABLED, self.guild.features)

	def assert_over(self) :
		self.assertFalse(self.raid())
		self.assert_as_before()
		self.assertEqual(self.guild.features, ["COMMUNITY"])
		self.assertIsNone(Lockdown.get(GUILD, Lockdown.RAID))
		self.assertEqual(Scheduler.pending(GUILD, RaidDetection.END), [])

	async def later(self, minutes) :
		"""The clock moves on, and the scheduler looks what is due."""
		self.now += minutes * 60
		Scheduler.run_due(datetime.now(timezone.utc) + timedelta(minutes=minutes))
		await self.settled(asyncio.sleep(0))


class TestDetection(RaidCase) :

	async def test_a_burst_of_joins(self) :
		await self.joins(9)
		self.assertFalse(self.raid())
		await self.joins(1, first=NEW + 9)
		self.assert_protected()
		self.alerts.assert_called_once()
		self.assertIn("10 members joined within 30 seconds", self.alerts.call_args.args[1])
		self.assertIn("looks like a raid", self.log.call_args.args[2].text)

	async def test_normal_joins(self) :
		await self.joins(40, apart=3.5)  # ten take 31.5 seconds
		self.assertFalse(self.raid())
		await self.joins(10, apart=3.3, first=NEW + 100)
		self.assertTrue(self.raid())

	async def test_a_flood_of_messages(self) :
		self.setting(ConfigMapping.RAID_MESSAGES, 20)
		for _ in range(3) :
			await self.writes(*[OTHER] * 19)
			self.now += 11
		self.assertFalse(self.raid())
		await self.writes(*[OTHER, MOD] * 10)
		self.assert_protected()
		self.assertIn("20 messages were posted", self.alerts.call_args.args[1])
		self.cases.assert_not_called()

	async def test_bots_and_webhooks_do_not_count(self) :
		self.setting(ConfigMapping.RAID_MESSAGES, 5)
		bot = self.add(NEW)
		await self.writes(*[OTHER] * 20, webhook=5)
		bot._user.bot = True
		await self.writes(*[NEW] * 20)
		for _ in range(20) :
			RaidDetection.on_join(bot)
		RaidDetection.on_message(SimpleNamespace(guild=None, author=bot, webhook_id=None))
		self.assertFalse(self.raid())

	async def test_off_by_default_and_with_the_module(self) :
		ConfigData().remove_key(GUILD, ConfigMapping.RAID_ENABLED)
		await self.joins(30)
		self.setting(ConfigMapping.RAID_ENABLED, "ENABLED")
		self.setting(Modules.get(Modules.SAFETY).key, "DISABLED")
		await self.joins(30)
		self.assertFalse(self.raid())

	async def test_each_part_can_be_switched_off(self) :
		self.setting(ConfigMapping.RAID_JOINS, 0)
		self.setting(ConfigMapping.RAID_MESSAGES, 0)
		await self.joins(30)
		await self.writes(*[OTHER] * 300)
		self.assertFalse(self.raid())
		self.setting(ConfigMapping.RAID_JOINS, 1)
		await self.joins(1)
		self.assertTrue(self.raid())

	async def test_no_database_per_message(self) :
		await self.writes(OTHER)
		with patch.object(DatabaseTransactions, "createsession", side_effect=AssertionError("a query")) :
			for _ in range(50) :
				RaidDetection.on_message(SimpleNamespace(guild=self.guild, author=self.member(OTHER), webhook_id=None))

	async def test_raid_detection_comes_first(self) :
		self.assertIs(joins_listener.ON_JOIN[0], RaidDetection.on_join)

	async def test_it_starts_once(self) :
		await self.joins(40)
		self.alerts.assert_called_once()
		self.assertEqual(self.invites, ["paused"])


class TestProtection(RaidCase) :

	async def test_new_members_who_write_are_timed_out_once(self) :
		self.add(NEW + 50, joined=datetime.now(timezone.utc) - timedelta(minutes=50))
		self.add(NEW + 51, joined=datetime.now(timezone.utc) - timedelta(hours=2))
		self.add(NEW + 52, roles=[ADMINS])
		await self.writes(NEW + 50)
		self.cases.assert_not_called()
		await self.joins(10)
		await self.writes(NEW, NEW, NEW + 50, NEW + 51, NEW + 52, OTHER, MOD, OWNER)
		self.assertEqual([call.args[2].id for call in self.cases.call_args_list], [NEW, NEW + 50])
		call = self.cases.call_args
		self.assertEqual(call.args[1], CaseType.TIMEOUT)
		self.assertEqual(call.kwargs, {"source" : CaseSource.SAFETY, "duration" : timedelta(hours=1), "tell" : False})

	async def test_no_timeouts_if_staff_do_not_want_them(self) :
		self.setting(ConfigMapping.RAID_TIMEOUT_MINUTES, 0)
		await self.joins(10)
		await self.writes(NEW)
		self.cases.assert_not_called()

	async def test_a_refused_timeout_is_tried_again_a_few_times(self) :
		self.cases.side_effect = CaseRefused("busy")
		await self.joins(10)
		with self.assertLogs(level="WARNING") :
			for _ in range(6) :
				await self.writes(NEW)
		self.assertEqual(self.cases.call_count, RaidDetection.TRIES)

	async def test_a_real_timeout_without_a_dm(self) :
		member = self.add(NEW)
		self.guild.get_role(base.base.BOT_ROLE)._permissions |= bits("moderate_members")
		with patch.object(Cases.PunishmentDMs, "send", AsyncMock()) as dm, \
				patch.object(Cases, "_punish", AsyncMock(return_value=member)) :
			result = await Cases.open_case(self.guild, CaseType.TIMEOUT, member, "Raid", source=CaseSource.SAFETY,
			                               duration=timedelta(minutes=60), tell=False)
		self.assertEqual((result.case.source, result.case.type), ("safety", "timeout"))
		dm.assert_not_called()

	async def test_without_channels_only_the_invites(self) :
		ConfigData().remove_key(GUILD, ConfigMapping.RAID_CHANNELS)
		await self.joins(10)
		self.assertEqual(self.state(), base.BEFORE)
		self.assertIn(INVITES_DISABLED, self.guild.features)
		self.assertIn("The invites are paused.", self.alerts.call_args.args[1])
		self.assertIn("No channels are locked", self.alerts.call_args.args[1])

	async def test_panic_mode_too(self) :
		self.setting(ConfigMapping.RAID_PANIC, "ENABLED")
		await self.joins(10)
		self.assert_locked(*base.CHANNELS)
		self.assertEqual(Panic.state(GUILD).cause, Lockdown.RAID_DETECTION)
		self.assertIn("Panic mode is still on", await self.settled(RaidDetection.end(self.guild, ADMIN)))
		self.assert_locked(*base.CHANNELS)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_over()

	async def test_a_failing_database_still_alerts(self) :
		with patch.object(Lockdown, "start", side_effect=LockdownError("Not saved.")) :
			await self.joins(10)
		self.assertIn("Not saved.", self.alerts.call_args.args[1])
		self.assertEqual(self.state(), base.BEFORE)
		await self.later(11)
		self.assertFalse(self.raid())


class TestEnding(RaidCase) :

	async def asyncSetUp(self) :
		await self.joins(10)

	async def test_after_a_quiet_period(self) :
		await self.later(9)
		self.assert_protected()
		await self.later(11)
		self.assert_over()
		self.assertIn("after a quiet period", self.alerts.call_args.args[1])

	async def test_activity_makes_it_last_longer(self) :
		self.now += 8 * 60
		await self.writes(NEW)
		await self.writes(OTHER)
		self.now -= 8 * 60
		await self.later(11)  # 3 minutes after the new member wrote
		self.assert_protected()
		self.assertEqual(len(Scheduler.pending(GUILD, RaidDetection.END)), 1)
		await self.later(20)
		self.assert_over()

	async def test_normal_messages_do_not(self) :
		self.now += 8 * 60
		await self.writes(OTHER, MOD)
		self.now -= 8 * 60
		await self.later(11)
		self.assert_over()

	async def test_by_hand(self) :
		await self.writes(NEW)
		text = await self.settled(RaidDetection.end(self.guild, ADMIN))
		self.assertIn("1 new member(s) were timed out", text)
		self.assert_over()
		self.alerts.assert_called_once()
		self.assertIsNone(await self.settled(RaidDetection.end(self.guild, ADMIN)))
		await self.joins(9, first=NEW + 20)
		self.assertFalse(self.raid(), "it counts from zero again")

	async def test_after_a_restart(self) :
		self.forget()
		RaidDetection.reset()
		self.cog._resumed.clear()
		await self.settled(self.cog.finish_what_a_restart_interrupted())
		self.assert_protected()
		await self.writes(NEW, OTHER)
		self.assertEqual(self.cases.call_count, 1)
		await self.later(11)
		self.assert_over()

	async def test_a_failing_end_is_tried_again(self) :
		with patch.object(Lockdown, "stop", side_effect=LockdownError("down")), self.assertLogs(level="ERROR") :
			await self.later(11)
		self.assert_protected()
		await self.later(17)
		self.assert_over()

	async def test_so_is_the_end_of_panic_mode(self) :
		Panic.set_maximum(GUILD, 1)
		await self.settled(Panic.on(self.guild, ADMIN))
		with patch.object(Lockdown, "stop", side_effect=LockdownError("down")), self.assertLogs(level="ERROR") :
			await self.later(61)
		self.assertIsNotNone(Panic.ends_at(GUILD))
		await self.later(70)
		self.assertIsNone(Panic.state(GUILD))


class TestCommands(RaidCase) :

	def command(self, name) :
		return next(c for c in self.cog.walk_app_commands() if c.qualified_name == name)

	async def test_settings(self) :
		self.assertIn("at least one", (await self.run_command("raid settings")).replies[0])
		await self.run_command("raid settings", joins=1, panic=True, timeout=0)
		self.assertEqual([RaidDetection.number(GUILD, key) for key in RaidDetection.NUMBERS], [1, 30, 100, 0, 10])
		await self.run_command("raid switch", SimpleNamespace(value="off"))
		text = (await self.run_command("raid status")).replies[0]
		for part in ("**Raid detection:** off", "1 within 30 seconds", "nothing happens", "Panic mode in a raid: yes",
		             f"<#{GENERAL}>", "**Timeout Members**") :
			self.assertIn(part, text)

	async def test_numbers_outside_the_limits(self) :
		self.setting(ConfigMapping.RAID_QUIET_MINUTES, 0)
		self.setting(ConfigMapping.RAID_JOINS, 99999)
		self.setting(ConfigMapping.RAID_MESSAGES, "many")
		self.assertEqual([RaidDetection.number(GUILD, key) for key in RaidDetection.NUMBERS], [500, 30, 100, 60, 1])

	async def test_channels(self) :
		add, remove = SimpleNamespace(value="add"), SimpleNamespace(value="remove")
		self.assertIn("already", (await self.run_command("raid channel", add, GENERAL)).replies[0])
		await self.run_command("raid channel", add, VOICE)
		self.assertEqual([c.id for c in RaidDetection.channels(self.guild)], sorted([GENERAL, VOICE]))
		await self.run_command("raid channel", remove, GENERAL)
		self.assertIn("isn't on the list", (await self.run_command("raid channel", remove, GENERAL)).replies[0])

	async def test_end(self) :
		self.assertIn("no raid", (await self.run_command("raid end")).replies[0])
		await self.joins(10)
		self.assertIn("A raid is going on", (await self.run_command("raid status")).replies[0])
		self.assertIn("Raid protection ended", (await self.settled(self.run_command("raid end"))).replies[0])
		self.assert_over()


if __name__ == "__main__" :
	unittest.main()
