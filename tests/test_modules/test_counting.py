"""Tests for counting channels (classes/engagement/Counting.py, listeners/Counting.py, /counting, overhaul item 08-1).

The server is made of real discord.py objects; messages and Discord's answers are faked. Runs against the test
database, and the queue is drained by hand. EngagementCase is also the base of the other tests of section 08.
"""
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.engagement import Counting  # noqa: E402
from classes.gdpr import Registry, Sources  # noqa: E402, F401
from classes.kernel import Modules, Scheduler, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging.LogRouter import LogRouter  # noqa: E402
from classes.support.PermissionNotice import PermissionNotice  # noqa: E402
from database.transactions.CountingTransactions import CountingTransactions, DELETE_ONLY, Outcome, RESET  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from listeners.Counting import CountingListener  # noqa: E402
from modules.Counting import CountingCommands  # noqa: E402
from tests.test_modules import test_role_panels as server_tests  # noqa: E402
from tests.test_modules.test_role_panels import (BOT, BOT_ROLE, CHANNEL, GUILD, KEY, MEMBER, OTHER_CHANNEL,  # noqa: E402
                                                 OTHER_GUILD, OWNER, RED, STAFF, STAFF_ROLE)

MODULE = Modules.get(Modules.ENGAGEMENT).key
FRIEND = 5
NEEDED = {name : True for name in ("view_channel", "send_messages", "add_reactions", "read_message_history",
                                  "manage_messages", "embed_links", "manage_roles", "manage_threads",
                                  "send_messages_in_threads")}


def http_error(status, code=0) :
	kind = {403 : discord.Forbidden, 404 : discord.NotFound}.get(status, discord.HTTPException)
	return kind(SimpleNamespace(status=status, reason="no"), {"code" : code, "message" : "no"})


class EngagementCase(unittest.IsolatedAsyncioTestCase) :
	"""A server with the Engagement module on."""

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "Test", 5, None)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)
		Counting.forget()
		self.addCleanup(Counting.forget)
		Queue().clear()
		self.addCleanup(self.close_queue)
		self.server = server_tests.Server()
		self.server.roles[FRIEND] = []
		self.guild = self.server.guild
		self.guild._add_member(self.server.member(FRIEND))
		self.server.permit(BOT_ROLE, **NEEDED)
		self.server.permit(STAFF_ROLE, manage_guild=True)
		self.config = {MODULE : "ENABLED"}
		self.start(patch.dict(ConfigData().data, {str(GUILD) : self.config}))
		self.notice = self.start(patch.object(PermissionNotice, "notify", new=AsyncMock()))
		self.log = self.start(patch.object(LogRouter, "post", return_value=True))
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None, user=SimpleNamespace(id=BOT))
		self.message_id = 7000

	def start(self, patcher) :
		started = patcher.start()
		self.addCleanup(patcher.stop)
		return started

	@staticmethod
	def close_queue() :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()

	async def drain(self) :
		while not Queue().empty() :
			await Queue().start()

	def user(self, user_id) -> discord.Member :
		return self.guild.get_member(user_id)

	def click(self, user=OWNER, channel=CHANNEL, **attributes) -> server_tests.Click :
		return server_tests.Click(self.guild, self.user(user), channel=self.guild.get_channel(channel), extras={},
		                          client=self.bot, command=None, **attributes)

	def message(self, content, author=MEMBER, channel=None, **attributes) -> MagicMock :
		self.message_id += 1
		channel = channel or self.guild.get_channel(CHANNEL)
		message = MagicMock(spec=discord.Message, id=self.message_id, content=content, author=self.user(author) if isinstance(author, int) else author,
		                    guild=self.guild, channel=channel, webhook_id=None)
		message.is_system.return_value = False
		message.configure_mock(**attributes)
		return message


class CountingCase(EngagementCase) :

	def setUp(self) :
		super().setUp()
		self.rows = CountingTransactions()
		self.listener = CountingListener(self.bot)
		self.sent = []
		self.add()

		async def send(channel, text, *, allowed_mentions) :
			self.assertEqual(allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())
			self.sent.append(text)
			return SimpleNamespace(id=9000 + len(self.sent))

		self.start(patch.object(discord.TextChannel, "send", send))

	def add(self, mode=RESET, role=None, channel=CHANNEL) :
		self.rows.remove(channel)
		self.rows.add(channel, GUILD, mode, role)
		Counting.forget()

	def row(self) :
		return self.rows.get(CHANNEL)

	async def say(self, content, author=MEMBER, drain=True, **attributes) :
		message = self.message(content, author, **attributes)
		await self.listener.on_message(message)
		if drain :
			await self.drain()
		return message

	async def count_to(self, number) :
		"""Two members take turns."""
		for n in range(self.row().current + 1, number + 1) :
			message = await self.say(str(n), MEMBER if n % 2 else FRIEND)
		return message

	def deleted(self, *message_ids) :
		return self.listener.on_raw_bulk_message_delete(
			SimpleNamespace(guild_id=GUILD, channel_id=CHANNEL, message_ids=set(message_ids)))


class TestRules(CountingCase) :

	async def test_a_number_that_automod_removes_does_not_count(self) :
		await self.say("1")
		with patch("listeners.Counting.Engine.check", AsyncMock(return_value=SimpleNamespace(removed=True))) :
			await self.say("9", author=FRIEND)
		self.assertEqual(self.row().current, 1)

	async def test_the_right_number(self) :
		message = await self.say(" 1 ")
		message.add_reaction.assert_awaited_once_with("✅")
		row = self.row()
		self.assertEqual((row.current, row.last_counter_id, row.last_message_id, row.high_score),
		                 (1, MEMBER, message.id, 1))
		self.assertEqual(self.sent, [])

	async def test_a_wrong_number_starts_again(self) :
		await self.count_to(4)
		message = await self.say("6")
		message.add_reaction.assert_awaited_once_with("❌")
		message.delete.assert_not_awaited()
		self.assertIn(f"<@{MEMBER}> ruined the count at **4**: the next number was 5.", self.sent[0])
		self.assertIn("High score: 4", self.sent[0])
		row = self.row()
		self.assertEqual((row.current, row.last_counter_id, row.last_message_id, row.high_score), (0, None, None, 4))
		await self.say("1")  # also by who ruined it
		self.assertEqual(self.row().current, 1)

	async def test_only_deleting_wrong_numbers(self) :
		self.add(DELETE_ONLY, role=RED)
		await self.count_to(3)
		message = await self.say("9", FRIEND)
		message.delete.assert_awaited_once()
		message.add_reaction.assert_not_awaited()
		self.assertEqual((self.row().current, self.sent, self.server.roles[FRIEND]), (3, [], []))

	async def test_twice_in_a_row_is_deleted_without_a_reset(self) :
		await self.count_to(3)
		for number in ("4", "99") :
			message = await self.say(number)
			message.delete.assert_awaited_once()
			message.add_reaction.assert_not_awaited()
		self.assertEqual((self.row().current, self.sent), (3, []))

	async def test_nothing_to_ruin_at_zero(self) :
		self.add(role=RED)
		message = await self.say("5")
		message.add_reaction.assert_awaited_once_with("❌")
		self.assertEqual((self.sent, self.server.roles[MEMBER]), ([], []))

	async def test_talk_is_left_alone(self) :
		await self.count_to(2)
		for text in ("", "3!", "3 4", "-3", "3.0", "٣", "three", "0x3") :
			message = await self.say(text)
			message.add_reaction.assert_not_awaited()
			message.delete.assert_not_awaited()
		self.assertEqual(self.row().current, 2)

	async def test_an_absurdly_long_number_is_just_wrong(self) :
		await self.count_to(2)
		await self.say("9" * 4000)
		self.assertEqual(self.row().current, 0)

	async def test_the_high_score_and_its_date_stay(self) :
		await self.count_to(3)
		reached = self.row().high_score_at
		self.assertLess(datetime.now(timezone.utc) - reached, timedelta(minutes=1))
		await self.say("9", FRIEND)
		await self.count_to(2)
		self.assertEqual((self.row().high_score, self.row().high_score_at), (3, reached))

	async def test_who_and_where_does_not_count(self) :
		await self.say("1", channel=self.guild.get_channel(OTHER_CHANNEL))
		await self.say("1", webhook_id=4)
		await self.say("1", author=SimpleNamespace(id=8, bot=True))
		self.config[MODULE] = "DISABLED"
		await self.say("1")
		self.assertEqual(self.row().current, 0)

	async def test_two_numbers_at_the_same_moment(self) :
		"""Through the listener, and in the database itself: only one of them can count."""
		await self.say("1", MEMBER, drain=False)
		second = await self.say("1", FRIEND, drain=False)
		await self.drain()
		second.add_reaction.assert_awaited_once_with("❌")
		for _ in range(5) :
			self.add()
			with ThreadPoolExecutor(8) as pool :
				found = list(pool.map(lambda n : self.rows.count(CHANNEL, 1, 100 + n, 200 + n).outcome, range(2)))
			self.assertEqual(sorted(found), [Outcome.RIGHT, Outcome.RUINED])
		self.add()
		with ThreadPoolExecutor(8) as pool :
			found = list(pool.map(lambda n : self.rows.count(CHANNEL, 1, 100, 200 + n).outcome, range(8)))
		self.assertEqual((found.count(Outcome.RIGHT), found.count(Outcome.TWICE), self.row().current), (1, 7, 1))

	async def test_missing_permissions_are_reported(self) :
		await self.count_to(1)
		message = self.message("2")
		message.delete.side_effect = http_error(403)
		await self.listener.on_message(message)
		await self.drain()
		self.assertEqual(self.notice.await_args.kwargs["missing"], ["manage_messages"])


class TestLatestNumber(CountingCase) :

	async def test_deleted(self) :
		last = await self.count_to(2)
		await self.listener.on_raw_message_delete(SimpleNamespace(guild_id=GUILD, channel_id=CHANNEL, message_id=last.id))
		await self.drain()
		self.assertEqual(self.sent, [f"user{FRIEND}: 2"])
		self.assertEqual(self.row().last_message_id, 9001)
		await self.say("3")
		self.assertEqual(self.row().current, 3)

	async def test_the_repost_is_kept_up_too(self) :
		last = await self.count_to(2)
		await self.deleted(last.id)
		await self.deleted(last.id)  # an edit and a delete right after each other
		await self.drain()
		self.assertEqual(len(self.sent), 1)
		await self.deleted(9001, 5)
		await self.drain()
		self.assertEqual(len(self.sent), 2)

	async def test_an_older_number_or_a_reset(self) :
		first = await self.count_to(1)
		await self.count_to(2)
		await self.deleted(first.id)
		last = await self.say("9")
		await self.deleted(last.id)
		await self.drain()
		self.assertEqual(len(self.sent), 1)  # the announcement

	async def test_not_when_the_count_went_on(self) :
		last = await self.count_to(2)
		await self.deleted(last.id)
		await self.say("3", drain=False)
		await self.drain()
		self.assertEqual(self.sent, [])

	async def test_edited(self) :
		last = await self.count_to(2)

		async def edit(content) :
			last.content = content
			await self.listener.on_raw_message_edit(SimpleNamespace(guild_id=GUILD, message=last))
			await self.drain()

		await edit("2 ")
		self.assertEqual(self.sent, [])
		await edit("22")
		self.assertEqual(self.sent, [f"user{FRIEND}: 2"])
		await edit("222")
		self.assertEqual(len(self.sent), 1)

	async def test_a_name_cannot_ping_or_format(self) :
		self.user(FRIEND).nick = "@everyone **x**"
		last = await self.count_to(2)
		await self.deleted(last.id)
		await self.drain()
		self.assertNotIn("@everyone", self.sent[0])
		self.assertIn("\\*\\*x", self.sent[0])

	async def test_the_channel_is_deleted(self) :
		await self.listener.on_guild_channel_delete(self.guild.get_channel(CHANNEL))
		self.assertIsNone(self.row())
		self.assertNotIn(CHANNEL, Counting.channels())


class TestRuinedRole(CountingCase) :

	def setUp(self) :
		super().setUp()
		self.add(role=RED)

	async def ruin(self) :
		await self.count_to(2)
		await self.say("9")

	def pending(self) :
		return Scheduler.pending(GUILD, Counting.RUINED_KIND, MEMBER)

	async def run_due(self, after) :
		Scheduler.run_due(datetime.now(timezone.utc) + after)
		await self.drain()

	async def test_given_and_taken_off_after_a_restart(self) :
		await self.ruin()
		self.assertEqual(self.server.roles[MEMBER], [RED])
		await self.run_due(timedelta(hours=23, minutes=59))
		self.assertEqual(self.server.roles[MEMBER], [RED])
		Scheduler._handlers.clear()
		CountingListener(self.bot)  # what a restart does; nothing else is remembered
		self.rows.remove(CHANNEL)
		self.config[MODULE] = "DISABLED"
		await self.run_due(timedelta(hours=24, minutes=1))
		self.assertEqual((self.server.roles[MEMBER], self.pending()), ([], []))

	async def test_ruining_it_again_starts_the_24_hours_over(self) :
		await self.ruin()
		first, = self.pending()
		self.guild._add_member(self.server.member(MEMBER))
		await self.ruin()
		second, = self.pending()
		self.assertGreater(second.run_at, first.run_at)

	async def test_a_role_they_had_already_is_not_the_bots_to_take(self) :
		self.server.roles[MEMBER].append(RED)
		self.guild._add_member(self.server.member(MEMBER))
		await self.ruin()
		self.assertEqual(self.pending(), [])

	async def test_checked_again_when_given(self) :
		self.server.permit(RED, manage_messages=True)
		await self.ruin()
		self.assertEqual((self.server.roles[MEMBER], self.pending()), ([], []))
		self.assertIn("staff permissions", self.log.call_args.args[2].text)

	async def test_a_deleted_role(self) :
		self.guild._remove_role(RED)
		await self.ruin()
		self.assertIn("was deleted", self.log.call_args.args[2].text)

	async def test_taking_it_off_is_tried_again(self) :
		await self.ruin()
		self.server.errors[RED] = http_error(403)
		with patch.object(self.guild._state.http, "remove_role", side_effect=http_error(403)) :
			await self.run_due(timedelta(hours=25))
		self.assertEqual(self.server.roles[MEMBER], [RED])
		self.assertIn("can't take a temporary role off", self.log.call_args.args[2].text)
		self.assertEqual(self.pending()[0].details["tries"], 1)
		self.server.errors.clear()
		await self.run_due(timedelta(hours=27))
		self.assertEqual((self.server.roles[MEMBER], self.pending()), ([], []))

	async def test_who_left_is_forgotten(self) :
		await self.ruin()
		self.guild._remove_member(self.user(MEMBER))
		self.guild._state.http.get_member = AsyncMock(side_effect=http_error(404))
		await self.run_due(timedelta(hours=25))
		self.assertEqual(self.pending(), [])


class TestCommands(CountingCase) :

	async def use(self, command, user=OWNER, channel=CHANNEL, **options) -> str :
		click = self.click(user, channel)
		click.command = SimpleNamespace(qualified_name=command.name)
		await command.callback(CountingCommands(None), click, **options)
		return click.answer

	def role(self, role_id) :
		return self.guild.get_role(role_id)

	async def test_set_up(self) :
		other = self.guild.get_channel(OTHER_CHANNEL)
		mode = app_commands.Choice(name="", value=DELETE_ONLY)
		answer = await self._setup(other, mode, RED)
		self.assertIn(f"now count in <#{OTHER_CHANNEL}>", answer)
		row = self.rows.get(OTHER_CHANNEL)
		self.assertEqual((row.mode, row.ruined_role_id, row.current), (DELETE_ONLY, RED, 0))
		self.assertIn(OTHER_CHANNEL, Counting.channels())
		self.assertIn("already count", await self._setup(other))

	async def _setup(self, channel, mode=None, role=None, user=OWNER) :
		click = self.click(user)
		await CountingCommands.setup_channel.callback(CountingCommands(None), click, channel, mode,
		                                              self.role(role) if role else None)
		return click.answer

	async def test_the_role_is_checked_when_picked(self) :
		other = self.guild.get_channel(OTHER_CHANNEL)
		self.assertIn("too powerful", await self._setup(other, role=STAFF_ROLE))
		self.assertIn("not below your highest role", await self._setup(other, role=STAFF_ROLE, user=STAFF))
		self.assertIsNone(self.rows.get(OTHER_CHANNEL))

	async def test_missing_permissions(self) :
		self.server.permit(BOT_ROLE, view_channel=True, send_messages=True)
		with patch.object(PermissionNotice, "respond", new=AsyncMock()) as respond :
			await self._setup(self.guild.get_channel(OTHER_CHANNEL))
		self.assertEqual(respond.await_args.kwargs["missing"],
		                 ["add_reactions", "read_message_history", "manage_messages"])
		self.assertIsNone(self.rows.get(OTHER_CHANNEL))

	async def test_settings(self) :
		await self.count_to(3)
		self.assertIn("start again at 1", await self.use(CountingCommands.settings))
		answer = await self.use(CountingCommands.settings, ruined_role=self.role(RED),
		                        wrong_number=app_commands.Choice(name="", value=DELETE_ONLY))
		self.assertIn(f"<@&{RED}>", answer)
		self.assertEqual((self.row().mode, self.row().ruined_role_id, self.row().current), (DELETE_ONLY, RED, 3))
		await self.use(CountingCommands.settings, ruined_role=self.guild.default_role)
		self.assertIsNone(self.row().ruined_role_id)
		self.assertIn("too powerful", await self.use(CountingCommands.settings, ruined_role=self.role(STAFF_ROLE)))

	async def test_reset(self) :
		await self.count_to(3)
		self.assertIn("It was at 3", await self.use(CountingCommands.reset, number=41))
		await self.drain()
		self.assertIn("**42**", self.sent[-1])
		await self.say("42", FRIEND)
		self.assertEqual((self.row().current, self.row().high_score), (42, 42))

	async def test_stop(self) :
		await self.use(CountingCommands.stop)
		self.assertIsNone(self.row())
		self.assertIn("Nobody counts in", await self.use(CountingCommands.stop))
		message = await self.say("1")
		message.add_reaction.assert_not_awaited()

	async def test_stats_only_show_what_the_member_can_see(self) :
		await self.count_to(3)
		answer = await self.use(CountingCommands.stats, user=MEMBER)
		self.assertIn("at **3**, so the next number is 4. High score: **3**, reached <t:", answer)
		self.server.permit(GUILD)
		self.assertIn("no counting channel", await self.use(CountingCommands.stats, user=MEMBER))

	async def test_who_may(self) :
		for command in (CountingCommands.setup_channel, CountingCommands.settings, CountingCommands.reset,
		                CountingCommands.stop) :
			check, = command.checks
			self.assertTrue(check(self.click(STAFF)))
			self.assertFalse(check(self.click(MEMBER)))
		self.assertEqual(CountingCommands.stats.checks, [])

	async def test_another_channel_than_the_staff_groups(self) :
		"""A staff group limited to the channel the command is used in can't change another one."""
		StaffScopes._cache[GUILD] = (StaffScopes.Group(STAFF_ROLE, "admin", frozenset({StaffScopes.MANAGE_ENGAGEMENT}),
		                                               frozenset({OTHER_CHANNEL})),)
		answer = await self.use(CountingCommands.stop, user=STAFF, channel=OTHER_CHANNEL)
		self.assertIn("Nobody counts", answer)
		click = self.click(STAFF, OTHER_CHANNEL)
		await CountingCommands.stop.callback(CountingCommands(None), click, self.guild.get_channel(CHANNEL))
		self.assertIn("You can't change the count", click.answer)
		self.assertIsNotNone(self.row())


class TestPrivacy(CountingCase) :

	async def test_removal_forgets_the_last_counter(self) :
		await self.count_to(2)
		self.assertEqual(Registry.erase(FRIEND), [])
		self.assertEqual((self.row().current, self.row().last_counter_id), (2, None))

	async def test_removal_ends_the_role(self) :
		self.add(role=KEY)
		await self.count_to(2)
		await self.say("9")
		self.assertEqual(Registry.erase(MEMBER), [])
		Scheduler.run_due()
		await self.drain()
		self.assertEqual(self.server.roles[MEMBER], [])


if __name__ == "__main__" :
	unittest.main()
