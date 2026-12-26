"""Tests for the weekly digest (classes/analytics/Digest.py, modules/Analytics.py, tasks/AnalyticsTask.py, overhaul
item 09-3).

It comes once every Monday at 09:00 on the server's clock, also after a restart, downtime or a new time zone, with the
right days, numbers and arrows, and only the modules that are on.
"""
import unittest
from datetime import date, datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.analytics import Digest  # noqa: E402
from classes.analytics.Counters import Metric  # noqa: E402
from classes.kernel import Modules, Scheduler, ServerTime, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.CounterTransactions import CounterTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules.Analytics import DigestCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from tasks.AnalyticsTask import AnalyticsTask  # noqa: E402

GUILD, CHANNEL = 2901, 291
MONDAY = date(2026, 12, 21)
FORBIDDEN = discord.Forbidden(SimpleNamespace(status=403, reason=""), "no")


def utc(month, day, hour=0, minute=0, year=2026) -> datetime :
	return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class DigestCase(unittest.IsolatedAsyncioTestCase) :
	"""A server in UTC with the module on. The clock starts on Wednesday 16 December 2026."""

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		ServerTransactions().add(GUILD, "owner", "Numbers", 10, None)
		ConfigData().data.pop(str(GUILD), None)
		self.addCleanup(ConfigData().data.pop, str(GUILD), None)
		Queue().clear()
		self.addCleanup(Queue().clear)
		self.addCleanup(patch.stopall)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)
		self.switch(Modules.ANALYTICS)
		patch.object(ServerTime, "ON_ZONE_CHANGE", [Digest.check]).start()
		self.clock = patch.object(Digest, "_now", return_value=utc(12, 16, 12)).start()
		self.logged = patch.object(Digest.LogRouter, "post", return_value=True).start()
		self.notice = patch.object(Digest.PermissionNotice, "notify", AsyncMock()).start()
		self.missing = patch.object(Digest, "check_missing_channel_permissions", return_value=[]).start()
		self.channel = MagicMock(spec=discord.TextChannel, id=CHANNEL, mention=f"<#{CHANNEL}>", send=AsyncMock())
		self.channels = {CHANNEL : self.channel}
		self.guild = SimpleNamespace(id=GUILD, name="Numbers", unavailable=False, get_channel=self.channels.get,
		                             default_role=object(), owner=SimpleNamespace(send=AsyncMock()), owner_id=1)
		self.channel.guild = self.guild
		self.channel.permissions_for = lambda who : discord.Permissions(view_channel=False)
		self.bot = SimpleNamespace(guilds=[self.guild], get_guild=lambda i : self.guild if i == GUILD else None)
		patch.dict(Scheduler._handlers, {Digest.KIND : partial(Digest.on_due, self.bot)}, clear=True).start()
		Scheduler._queued.clear()

	@staticmethod
	def switch(name: str, on: bool = True) -> None :
		Modules.set_enabled(GUILD, name, on)
		ConfigData().load_guild(GUILD)

	@staticmethod
	def count(day: date, metric: Metric, value: int, dimension: str = "") -> None :
		CounterTransactions().add({(GUILD, day, metric.value, dimension) : value})

	async def at(self, moment: datetime) -> int :
		"""The clock says this, and what is due runs. Returns how many digests were posted by it."""
		self.clock.return_value = moment
		before = self.channel.send.await_count
		Scheduler.run_due(moment)
		while not Queue().empty() :
			await Queue().start()
		return self.channel.send.await_count - before

	def posted(self) -> str :
		return self.channel.send.await_args.args[0]

	@staticmethod
	def booked() -> list[datetime] :
		return [action.run_at for action in Scheduler.pending(GUILD, Digest.KIND)]


class TestWhen(DigestCase) :

	async def test_every_monday_once(self) :
		Digest.set_channel(GUILD, self.channel)
		self.assertEqual(self.booked(), [utc(12, 21, 9)])
		self.assertEqual(await self.at(utc(12, 21, 8, 59)), 0)
		self.assertEqual(await self.at(utc(12, 21, 9)), 1)
		self.assertIn("Weekly digest: 14 December to 20 December", self.posted())
		self.assertEqual(self.booked(), [utc(12, 28, 9)])
		self.assertEqual(await self.at(utc(12, 21, 9, 1)), 0)
		self.assertEqual(await self.at(utc(12, 28, 9)), 1)

	async def test_the_servers_clock_and_summer_time(self) :
		self.clock.return_value = utc(3, 18, 12)
		ServerTime.set_zone(GUILD, "Europe/Amsterdam")
		Digest.set_channel(GUILD, self.channel)
		self.assertEqual(self.booked(), [utc(3, 23, 8)])
		await self.at(utc(3, 23, 8))
		self.assertEqual(self.booked(), [utc(3, 30, 7)])

	async def test_setting_it_up_on_a_monday_after_nine_waits_a_week(self) :
		self.clock.return_value = utc(12, 21, 9, 5)
		Digest.set_channel(GUILD, self.channel)
		self.assertEqual(self.booked(), [utc(12, 28, 9)])

	async def test_another_channel_the_same_monday_doesnt_repeat_it(self) :
		Digest.set_channel(GUILD, self.channel)
		await self.at(utc(12, 21, 9))
		Digest.set_channel(GUILD, self.channel)
		self.assertEqual(await self.at(utc(12, 21, 10)), 0)
		self.assertEqual(self.booked(), [utc(12, 28, 9)])

	async def test_after_downtime_only_the_latest_and_late(self) :
		Digest.set_channel(GUILD, self.channel)
		Scheduler._queued.clear()
		self.assertEqual(await self.at(utc(1, 6, 15, year=2027)), 1)
		self.assertIn("28 December to 3 January", self.posted())
		self.assertEqual(self.booked(), [utc(1, 11, 9, year=2027)])

	async def test_a_restart_between_booking_and_posting(self) :
		Digest.set_channel(GUILD, self.channel)
		self.clock.return_value = utc(12, 21, 9)
		Scheduler.run_due(utc(12, 21, 9))
		await Queue().start()  # the timed action; the message itself still waits in the low lane
		self.assertEqual(self.channel.send.await_count, 0)
		self.assertEqual(len(Queue().low_priority_queue), 1)
		Queue().low_priority_queue.pop().close()
		Digest.check(GUILD)
		self.assertEqual(self.booked(), [utc(12, 21, 10)], "the hourly check leaves the new try alone")
		self.assertEqual(await self.at(utc(12, 21, 10)), 1)
		self.assertEqual(self.booked(), [utc(12, 28, 9)])

	async def test_two_tasks_for_the_same_monday_post_once(self) :
		Digest.set_channel(GUILD, self.channel)
		self.clock.return_value = utc(12, 21, 9)
		await Digest.post(self.guild, MONDAY)
		await Digest.post(self.guild, MONDAY)
		self.assertEqual(self.channel.send.await_count, 1)

	async def test_switched_off_module(self) :
		Digest.set_channel(GUILD, self.channel)
		self.switch(Modules.ANALYTICS, False)
		self.assertEqual(await self.at(utc(12, 21, 9)), 0)
		self.switch(Modules.ANALYTICS)
		self.assertEqual(await self.at(utc(12, 21, 12)), 0)
		self.assertEqual(await self.at(utc(12, 28, 9)), 1)

	async def test_stopping_it(self) :
		Digest.set_channel(GUILD, self.channel)
		Digest.set_channel(GUILD, None)
		self.assertEqual((self.booked(), await self.at(utc(12, 21, 9))), ([], 0))
		# The dashboard only takes the setting away.
		self.clock.return_value = utc(12, 16, 12)
		Digest.set_channel(GUILD, self.channel)
		ConfigData().remove_key(GUILD, ConfigMapping.DIGEST_CHANNEL)
		self.assertEqual((await self.at(utc(12, 21, 9)), self.booked()), (0, []))

	async def test_a_channel_set_on_the_dashboard(self) :
		ConfigData().add_key(GUILD, ConfigMapping.DIGEST_CHANNEL, CHANNEL, overwrite=True)
		await AnalyticsTask.check_digests.coro(SimpleNamespace(bot=self.bot))
		self.assertEqual(self.booked(), [utc(12, 21, 9)])


class TestTimeZoneChange(DigestCase) :

	def setUp(self) :
		super().setUp()
		ServerTime.set_zone(GUILD, "Europe/Amsterdam")
		Digest.set_channel(GUILD, self.channel)

	async def test_it_moves_along(self) :
		self.assertEqual(self.booked(), [utc(12, 21, 8)])
		ServerTime.set_zone(GUILD, "America/New_York")
		self.assertEqual(self.booked(), [utc(12, 21, 14)])

	async def test_no_second_one_when_the_clock_goes_back(self) :
		self.assertEqual(await self.at(utc(12, 21, 8)), 1)
		ServerTime.set_zone(GUILD, "America/New_York")  # where it's still 03:00 on Monday
		self.assertEqual(self.booked(), [utc(12, 28, 14)])

	async def test_a_monday_that_is_over_in_the_new_zone_isnt_skipped(self) :
		self.clock.return_value = utc(12, 21, 7)  # 08:00 in Amsterdam, 20:00 in Auckland
		ServerTime.set_zone(GUILD, "Pacific/Auckland")
		self.assertEqual(await self.at(utc(12, 21, 7, 1)), 1)
		self.assertEqual(self.booked(), [utc(12, 27, 20)])

	async def test_a_zone_set_on_the_dashboard(self) :
		ConfigData().add_key(GUILD, ConfigMapping.TIMEZONE, "Asia/Tokyo", overwrite=True)
		await Digest.check_all(self.bot)
		self.assertEqual(self.booked(), [utc(12, 21, 0)])

	async def test_a_handler_that_fails(self) :
		calls = []

		def broken(guild_id) :
			raise RuntimeError("no")

		with patch.object(ServerTime, "ON_ZONE_CHANGE", [broken, calls.append]), self.assertLogs(level="ERROR") :
			self.assertEqual(ServerTime.set_zone(GUILD, "Asia/Tokyo"), "Asia/Tokyo")
			self.assertIsNone(ServerTime.set_zone(GUILD, "Atlantis"))
		self.assertEqual(calls, [GUILD])

	async def test_the_task_registers_once(self) :
		with patch.object(ServerTime, "ON_ZONE_CHANGE", []), patch.object(AnalyticsTask, "write_counters"), \
				patch.object(AnalyticsTask, "check_digests") :
			AnalyticsTask(self.bot)
			AnalyticsTask(self.bot)
			self.assertEqual(ServerTime.ON_ZONE_CHANGE, [Digest.check])


class TestProblems(DigestCase) :

	def setUp(self) :
		super().setUp()
		Digest.set_channel(GUILD, self.channel)

	async def test_the_channel_is_gone(self) :
		self.channels.clear()
		await self.at(utc(12, 21, 9))
		self.assertEqual((self.booked(), Digest.channel_id(GUILD)), ([], None))
		await self.at(utc(12, 28, 9))
		self.logged.assert_called_once()
		self.assertIn("channel was deleted", self.logged.call_args.args[2].text)
		self.guild.owner.send.assert_not_awaited()

	async def test_without_a_log_the_owner_hears_it(self) :
		self.channels.clear()
		self.logged.return_value = False
		self.guild.owner.send.side_effect = FORBIDDEN  # closed DMs change nothing
		await self.at(utc(12, 21, 9))
		self.assertIn("**Numbers**", self.guild.owner.send.await_args.args[0])
		self.assertEqual(self.booked(), [])

	async def test_an_outage_isnt_a_deleted_channel(self) :
		self.guild.unavailable = True
		self.channels.clear()
		await self.at(utc(12, 21, 9))
		self.assertEqual(Digest.channel_id(GUILD), CHANNEL)
		self.guild.unavailable = False
		self.channels[CHANNEL] = self.channel
		self.assertEqual(await self.at(utc(12, 21, 10)), 1)

	async def test_no_permission_tells_staff_once_and_goes_on_next_week(self) :
		self.missing.return_value = ["send_messages"]
		for hour in range(26) :
			self.assertEqual(await self.at(utc(12, 21, 9) + timedelta(hours=hour)), 0)
		self.notice.assert_awaited_once()
		self.assertEqual(self.booked(), [utc(12, 28, 9)])
		self.missing.return_value = []
		self.assertEqual(await self.at(utc(12, 28, 9)), 1)

	async def test_discord_fails(self) :
		self.channel.send.side_effect = discord.DiscordServerError(SimpleNamespace(status=503, reason=""), "busy")
		await self.at(utc(12, 21, 9))
		self.channel.send.side_effect = None
		self.assertEqual(await self.at(utc(12, 21, 10)), 1)
		self.assertIn("14 December to 20 December", self.posted())


class TestNumbers(DigestCase) :

	def build(self) -> str :
		return Digest.build(GUILD, *Digest.week_before(GUILD, MONDAY))

	async def test_numbers_and_arrows(self) :
		for name in (Modules.FORUMS, Modules.BOOSTS) :
			self.switch(name)
		self.count(date(2026, 12, 7), Metric.JOINS, 4)
		self.count(date(2026, 12, 13), Metric.JOINS, 6)
		self.count(date(2026, 12, 14), Metric.JOINS, 1)
		self.count(date(2026, 12, 20), Metric.JOINS, 14)
		self.count(date(2026, 12, 21), Metric.JOINS, 500)  # this week
		self.count(date(2026, 12, 6), Metric.JOINS, 500)  # two weeks ago
		self.count(date(2026, 12, 10), Metric.MESSAGES, 2000, "5")
		self.count(date(2026, 12, 15), Metric.MESSAGES, 1000, "5")
		self.count(date(2026, 12, 15), Metric.MESSAGES, 500, "6")
		self.count(date(2026, 12, 15), Metric.BOOSTS, 2)
		self.assertEqual(self.build().splitlines(), [
			"**Weekly digest: 14 December to 20 December**", "-# Compared with the week before. Days are in UTC.",
			"**Members**", "- Joined: **15** ↑ 5 (50%)", "- Left: **0** = same", "- Left within 7 days of joining: **0** = same",
			"**Activity**", "- Messages: **1,500** ↓ 500 (25%)",
			"**Forums**", "- New posts: **0** = same", "- Solved posts: **0** = same",
			"**Boosts**", "- New boosters: **2** ↑ 2"])

	async def test_only_modules_that_are_on(self) :
		self.assertNotIn("Moderation", self.build())
		for name in (Modules.MODERATION, Modules.AUTOMOD) :
			self.switch(name)
		text = self.build()
		self.assertIn("Cases: ", text)
		self.assertIn("Messages that broke a rule: ", text)
		self.assertNotIn("Forums", text)

	async def test_tickets_follow_their_module(self) :
		without = {name : module for name, module in Modules.REGISTRY.items() if name != "TICKETS"}
		with patch.object(Modules, "REGISTRY", without) :
			self.assertNotIn("Tickets", self.build())
		self.count(date(2026, 12, 15), Metric.TICKETS_OPENED, 3)
		with patch.object(Modules, "REGISTRY", {**without, "TICKETS" : Modules.Module("TICKETS", "Tickets", "x")}) :
			self.assertNotIn("Tickets", self.build())
			self.switch("TICKETS")
			self.assertIn("- Opened: **3**\n- Closed: **0**", self.build())

	async def test_nothing_to_compare_with_yet(self) :
		self.count(date(2026, 12, 10), Metric.JOINS, 1)  # the bot came halfway through that week
		self.count(date(2026, 12, 15), Metric.JOINS, 5)
		text = self.build()
		self.assertIn("- Joined: **5**\n", text)
		self.assertNotIn("↑", text)
		self.assertIn("no complete week", text)

	async def test_always_seven_whole_days_that_follow_each_other(self) :
		for zone in ("UTC", "Europe/Amsterdam", "America/Los_Angeles", "Pacific/Auckland", "Pacific/Kiritimati") :
			ServerTime.set_zone(GUILD, zone)
			end = None
			for week in range(60) :  # through every clock change
				monday = MONDAY + timedelta(weeks=week)
				first, last = Digest.week_before(GUILD, monday)
				self.assertEqual((last - first).days, 6)
				self.assertLess(last, Digest._due(GUILD, monday).date(), "the last day is over")
				self.assertTrue(end is None or first == end + timedelta(days=1), zone)
				end = last
		self.assertEqual(first.weekday(), 6, "Sunday to Saturday where it's still Sunday in UTC")

	async def test_the_longest_one_fits_in_a_message(self) :
		for metric in Metric :
			self.count(date(2026, 12, 1), metric, 10 ** 9)
			self.count(date(2026, 12, 15), metric, 10 ** 12)
		for module in Modules.switchable() :
			self.switch(module.name)
		self.assertLess(len(self.build()), 1500)


class TestCommands(DigestCase) :

	def setUp(self) :
		super().setUp()
		self.cog = DigestCommands(None)
		self.change = patch("modules.Analytics.log_change").start()
		patch("modules.Analytics.check_missing_channel_permissions", self.missing).start()
		self.respond = patch("modules.Analytics.PermissionNotice.respond", AsyncMock()).start()
		self.allowed = patch("modules.Analytics.StaffScopes.has_scope", return_value=True).start()

	async def run_command(self, command, *arguments) -> str | None :
		interaction = SimpleNamespace(guild=self.guild, user=SimpleNamespace(id=1), channel=None)
		interaction.response = SimpleNamespace(is_done=lambda : False, send_message=AsyncMock())
		await command.callback(self.cog, interaction, *arguments)
		if not interaction.response.send_message.await_count :
			return None
		self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])
		return interaction.response.send_message.await_args.args[0]

	async def test_picking_and_stopping(self) :
		answer = await self.run_command(self.cog.channel, self.channel)
		self.assertIn(f"<t:{int(utc(12, 21, 9).timestamp())}:F> in <#{CHANNEL}>", answer)
		self.assertNotIn("⚠️", answer)
		self.assertIn("has stopped", await self.run_command(self.cog.channel))
		self.assertEqual(self.booked(), [])
		self.assertEqual(self.change.call_count, 2)
		self.assertIn("is off", await self.run_command(self.cog.channel))
		self.assertEqual(self.change.call_count, 2)

	async def test_a_warning_when_everyone_can_see_it(self) :
		self.channel.permissions_for = lambda who : discord.Permissions(view_channel=who is self.guild.default_role)
		self.assertIn("⚠️ Everyone can see", await self.run_command(self.cog.channel, self.channel))

	async def test_not_allowed_there(self) :
		self.allowed.return_value = False
		self.assertIn("You can't", await self.run_command(self.cog.channel, self.channel))
		self.allowed.return_value, self.missing.return_value = True, ["send_messages"]
		self.assertIsNone(await self.run_command(self.cog.channel, self.channel))
		self.respond.assert_awaited_once()
		self.assertIsNone(Digest.channel_id(GUILD))

	async def test_preview(self) :
		self.count(date(2026, 12, 1), Metric.JOINS, 1)
		self.count(date(2026, 12, 13), Metric.JOINS, 7)
		self.count(date(2026, 12, 14), Metric.JOINS, 2)
		self.count(date(2026, 12, 16), Metric.JOINS, 1)
		answer = await self.run_command(self.cog.preview)
		self.assertIn("This week so far: 14 December to 16 December", answer)
		self.assertIn("- Joined: **3** (the whole week before: 7)", answer)
		self.assertIn("No digest is planned", answer)
		Digest.set_channel(GUILD, self.channel)
		self.assertIn("The next digest comes", await self.run_command(self.cog.preview))


if __name__ == "__main__" :
	unittest.main()
