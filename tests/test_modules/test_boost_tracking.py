"""Tests for boost tracking (classes/boosts/Tracking.py, listeners/Boosts.py, tasks/BoostTask.py, overhaul item 16-1).

A boost's start and end are stored once, also when they happened while the bot was offline; servers and members that
aren't loaded yet never count as stopped; and a record goes 90 days after it ended.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import select, update

from classes.analytics import Counters
from classes.boosts import Tracking
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.support import RetentionPolicy
from database.database import Boosts, create_bot_database, drop_bot_database
from database.transactions.GdprTransactions import GdprTransactions
from database.transactions.ServerTransactions import ServerTransactions
from listeners.Boosts import BoostListener
from tasks.BoostTask import BoostTask

GUILD, SAM, ALEX = 2101, 41, 42
NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=200)


class BoostCase(unittest.IsolatedAsyncioTestCase) :
	"""A server with the module on, and members who boost or don't. Other boost tests use it too."""

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(GUILD, "owner", "Boosted", 10, None)
		self.switch(True)
		Counters.reset()
		self.members = {}
		self.guild = MagicMock(id=GUILD, unavailable=False, chunked=True, chunk=AsyncMock())
		type(self.guild).members = property(lambda guild : list(self.members.values()))
		self.guild.get_member = self.members.get
		self.bot = SimpleNamespace(guilds=[self.guild], get_guild=lambda i : self.guild if i == GUILD else None,
		                           wait_until_ready=AsyncMock())
		self.listener = BoostListener(self.bot)
		self.starts, self.ends = [], []
		self.set_handlers([lambda member, new : self.starts.append((member.id, new))],
		                  [lambda *arguments : self.ends.append(arguments)])

	def tearDown(self) :
		ConfigData().data.pop(str(GUILD), None)
		Counters.reset()
		drop_bot_database()

	def set_handlers(self, on_start: list, on_end: list) -> None :
		for name, handlers in (("ON_START", on_start), ("ON_END", on_end)) :
			patcher = patch.object(Tracking, name, handlers)
			patcher.start()
			self.addCleanup(patcher.stop)

	def switch(self, on: bool) -> None :
		Modules.set_enabled(GUILD, Modules.BOOSTS, on)
		ConfigData().load_guild(GUILD)

	def member(self, member_id: int = SAM, since: datetime | None = None) :
		self.members[member_id] = MagicMock(spec=discord.Member, id=member_id, guild=self.guild, premium_since=since)
		return self.members[member_id]

	async def boost(self, member_id: int = SAM, since: datetime | None = NOW) -> None :
		"""The member's boost date changes, as Discord tells the bot."""
		after = self.members.get(member_id) or self.member(member_id)
		before = MagicMock(spec=discord.Member, id=member_id, guild=self.guild, premium_since=after.premium_since)
		after.premium_since = since
		await self.listener.on_member_update(before, after)

	async def leave(self, member_id: int = SAM, user=None) -> None :
		member = self.members.pop(member_id, None)
		await self.listener.on_raw_member_remove(SimpleNamespace(guild_id=GUILD, user=user or member))

	@staticmethod
	def rows() -> list[Boosts] :
		return GdprTransactions().rows(select(Boosts).order_by(Boosts.id))

	@staticmethod
	def counted() -> int :
		return sum(count for (_, _, metric, _), count in Counters._buffer.items() if metric == Counters.Metric.BOOSTS)


class TestEvents(BoostCase) :

	async def test_start_and_end(self) :
		await self.boost()
		row = self.rows()[0]
		self.assertEqual((row.server_id, row.member_id, row.started_at, row.ended_at), (GUILD, SAM, NOW, None))
		self.assertEqual((self.starts, self.ends, self.counted()), ([(SAM, True)], [], 1))
		await self.boost(since=None)
		row, = self.rows()
		self.assertIsNotNone(row.ended_at)
		self.assertIsNone(row.left_at)
		self.assertEqual((self.ends, self.counted()), ([(GUILD, SAM, False)], 1))

	async def test_boosting_again_is_a_new_record(self) :
		await self.boost()
		await self.boost(since=None)
		await self.boost(since=NOW + timedelta(seconds=30))
		self.assertEqual([row.ended_at is None for row in self.rows()], [False, True])
		self.assertEqual((len(self.starts), self.counted()), (2, 2))

	async def test_other_changes_do_nothing(self) :
		self.member(since=OLD)
		with patch.object(Tracking, "BoostTransactions") as rows :
			await self.boost(since=OLD)
		rows.assert_not_called()

	async def test_leaving_ends_it(self) :
		await self.boost()
		await self.leave()
		row, = self.rows()
		self.assertIsNotNone(row.ended_at)
		self.assertIsNotNone(row.left_at)
		self.assertEqual(self.ends, [(GUILD, SAM, True)])

	async def test_leaving_when_the_bot_didnt_have_the_member_in_memory(self) :
		await self.boost()
		await self.leave(user=MagicMock(spec=discord.User, id=SAM))
		self.assertIsNotNone(self.rows()[0].left_at)

	async def test_members_who_didnt_boost_cost_nothing_when_they_leave(self) :
		self.member()
		with patch.object(Tracking, "BoostTransactions") as rows :
			await self.leave()
		rows.assert_not_called()

	async def test_a_failing_handler_does_not_stop_the_next(self) :
		def broken(*_) :
			raise RuntimeError("oops")

		Tracking.ON_START.insert(0, broken)
		with self.assertLogs(level="ERROR") :
			await self.boost()
		self.assertEqual(self.starts, [(SAM, True)])


class TestModuleOff(BoostCase) :

	async def test_nobody_is_stored_but_the_boost_is_counted(self) :
		self.switch(False)
		await self.boost()
		await Tracking.compare(self.guild)
		self.assertEqual((self.rows(), self.starts, self.counted()), ([], [], 1))

	async def test_a_stored_boost_still_ends(self) :
		await self.boost()
		self.switch(False)
		await self.boost(since=None)
		self.assertIsNotNone(self.rows()[0].ended_at)
		self.assertEqual(self.ends, [(GUILD, SAM, False)])


class TestComparing(BoostCase) :
	"""What happened while the bot was offline."""

	async def test_a_boost_that_started(self) :
		self.member(SAM, NOW - timedelta(hours=2))
		self.member(ALEX)
		await Tracking.compare(self.guild)
		self.assertEqual([(row.member_id, row.started_at) for row in self.rows()], [(SAM, NOW - timedelta(hours=2))])
		self.assertEqual((self.starts, self.counted()), ([(SAM, True)], 1))
		await Tracking.compare(self.guild)
		self.assertEqual((len(self.rows()), len(self.starts), self.counted()), (1, 1, 1), "only once")

	async def test_a_boost_that_ended_and_a_booster_who_left(self) :
		await self.boost(SAM)
		await self.boost(ALEX)
		self.members[SAM].premium_since = None
		del self.members[ALEX]
		await Tracking.compare(self.guild)
		self.assertEqual([(row.ended_at is None, row.left_at is None) for row in self.rows()], [(False, True), (False, False)])
		self.assertEqual(self.ends, [(GUILD, SAM, False), (GUILD, ALEX, True)])

	async def test_a_boost_that_ended_and_started_again(self) :
		await self.boost(since=OLD)
		self.members[SAM].premium_since = NOW
		await Tracking.compare(self.guild)
		self.assertEqual([(row.started_at, row.ended_at is None) for row in self.rows()], [(OLD, False), (NOW, True)])
		self.assertEqual((len(self.ends), self.starts[-1]), (1, (SAM, True)))

	async def test_boosters_from_before_the_module_was_on_are_not_new(self) :
		self.member(since=OLD)
		await Tracking.compare(self.guild)
		self.assertEqual((len(self.rows()), self.starts, self.counted()), (1, [(SAM, False)], 0))

	async def test_an_event_during_the_comparison_counts_once(self) :
		self.member(since=NOW)
		await Tracking.compare(self.guild)
		self.members[SAM].premium_since = None
		await self.boost()
		self.assertEqual((len(self.rows()), len(self.starts), self.counted()), (1, 1, 1))


class TestNotLoadedYet(BoostCase) :

	async def asyncSetUp(self) :
		await self.boost()
		self.gone = self.members.pop(SAM)

	async def test_an_unavailable_server_is_skipped(self) :
		self.guild.unavailable = True
		await Tracking.compare(self.guild)
		self.assertIsNone(self.rows()[0].ended_at)
		self.guild.chunk.assert_not_awaited()

	async def test_members_are_loaded_first(self) :
		self.guild.chunked = False
		self.guild.chunk.side_effect = lambda : self.members.update({SAM : self.gone})
		await Tracking.compare(self.guild)
		self.assertIsNone(self.rows()[0].ended_at)
		self.assertEqual(self.ends, [])

	async def test_an_outage_while_members_load(self) :
		self.guild.chunked = False
		self.guild.chunk.side_effect = lambda : setattr(self.guild, "unavailable", True)
		await Tracking.compare(self.guild)
		self.assertIsNone(self.rows()[0].ended_at)

	async def test_members_that_never_come(self) :
		self.guild.chunked = False
		self.guild.chunk = lambda : asyncio.sleep(30)
		with patch.object(Tracking, "MEMBERS_TIMEOUT", 0.01), self.assertLogs(level="WARNING") :
			await Tracking.compare(self.guild)
		self.assertIsNone(self.rows()[0].ended_at)

	async def test_one_failing_server_does_not_stop_the_others(self) :
		broken = MagicMock(id=5, unavailable=False, chunked=False, chunk=AsyncMock(side_effect=discord.ClientException))
		self.bot.guilds.insert(0, broken)
		with self.assertLogs(level="ERROR") :
			await Tracking.compare_all(self.bot)
		self.assertIsNotNone(self.rows()[0].left_at)

	async def test_the_task_waits_until_the_bot_is_ready_and_survives_errors(self) :
		task = BoostTask.__new__(BoostTask)
		task.bot = self.bot
		await BoostTask.before_compare_boosts(task)
		self.bot.wait_until_ready.assert_awaited_once()
		with patch.object(Tracking, "compare_all", AsyncMock(side_effect=RuntimeError)), self.assertLogs(level="ERROR") :
			await BoostTask.compare_boosts.coro(task)
		self.assertEqual(BoostTask.compare_boosts.hours, 1)


class TestFailedWrites(BoostCase) :

	async def test_the_next_comparison_saves_it(self) :
		"""A server without a row can't have boosts, and the write fails."""
		ServerTransactions().delete_permanent(GUILD)
		with patch.object(Modules, "is_enabled", return_value=True) :
			with self.assertRaises(Exception) :
				await self.boost()
			self.assertEqual((self.starts, self.counted()), ([], 0))
			ServerTransactions().add(GUILD, "owner", "Boosted", 10, None)
			await Tracking.compare(self.guild)
		self.assertEqual((len(self.rows()), self.starts, self.counted()), (1, [(SAM, True)], 1))


class TestRetention(BoostCase) :

	async def test_gone_90_days_after_it_ended(self) :
		for member_id, ended in ((1, 89), (2, 91), (3, None)) :
			await self.boost(member_id, since=OLD)
			if ended :
				GdprTransactions().apply(update(Boosts).where(Boosts.member_id == member_id).values(
					ended_at=NOW - timedelta(days=ended)))
		purge = next(p for p in RetentionPolicy.registered() if p.name == "boosts")
		self.assertEqual(purge.days, 90)
		self.assertEqual(purge.run(purge.days), 1)
		self.assertEqual([row.member_id for row in self.rows()], [1, 3], "a boost that is still going stays, however old")


if __name__ == "__main__" :
	unittest.main()
