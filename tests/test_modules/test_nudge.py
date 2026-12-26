"""Tests for the nudge ladder (classes/discordcontrollers/forum/Nudge.py, /forum nudge, overhaul item 02-7).

A quiet post goes through each step at the right time, a reply starts over, and skipped posts are left alone.
Runs against the test database; Discord is stubbed and the queue is drained by hand.
"""
import asyncio
import importlib.util
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import sqlalchemy as sa

from database.database import create_bot_database, drop_bot_database, engine

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import Nudge, Solved  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from listeners.ForumThreads import ForumThreads  # noqa: E402
from views.forum import PostCompanion  # noqa: E402

GUILD, FORUM, THREAD, OWNER, STAFF, OTHER = 1101, 11010, 110100, 1, 2, 3
STALE_TAG = SimpleNamespace(id=1115, name="Stale")
BUG_TAG = SimpleNamespace(id=1116, name="Bug")
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(coro) :
	return asyncio.run(coro)


def drain() :
	async def go() :
		while not Queue().empty() :
			await Queue().start()

	run(go())


class Clock(datetime) :
	"""datetime with a now() the test sets."""
	current = START

	@classmethod
	def now(cls, tz=None) :
		return cls.current


class NudgeTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		ForumTransactions().set_settings(FORUM, nudge_enabled=True)
		self.posts = ForumThreadTransactions()
		self.posts.add(THREAD, GUILD, FORUM, OWNER)
		self.posts.update(THREAD, last_activity_at=START)
		Clock.current = START
		self.patches = [patch.object(Nudge, "datetime", Clock),
		                patch.dict(ConfigData().data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}})]
		for p in self.patches :
			p.start()
		Queue().clear()
		self.forum = MagicMock(spec=discord.ForumChannel, id=FORUM, mention="#help")
		self.forum.available_tags = [STALE_TAG, BUG_TAG]
		self.forum.guild = SimpleNamespace(id=GUILD)
		self.forum.get_tag = lambda i : next((t for t in self.forum.available_tags if t.id == i), None)
		self.history = []
		self.thread = self.make_thread()
		self.forum.threads = [self.thread]

	def tearDown(self) :
		Queue().clear()
		for p in self.patches :
			p.stop()
		drop_bot_database()

	def make_thread(self, thread_id=THREAD) :
		thread = MagicMock(spec=discord.Thread, id=thread_id, parent_id=FORUM, archived=False, locked=False,
		                   owner_id=OWNER, applied_tags=[BUG_TAG], created_at=START)
		thread.parent = self.forum
		thread.flags = SimpleNamespace(pinned=False)
		thread.guild = SimpleNamespace(id=GUILD, me=object())
		thread.permissions_for = lambda who : discord.Permissions(manage_threads=True)
		thread.send = AsyncMock()

		async def edit(**changes) :
			for name, value in changes.items() :
				setattr(thread, name, value)

		async def add_tags(*tags, reason=None) :
			thread.applied_tags = thread.applied_tags + list(tags)

		async def remove_tags(*tags, reason=None) :
			thread.applied_tags = [t for t in thread.applied_tags if t not in tags]

		async def history(limit=None) :
			for message in self.history :
				yield message

		thread.edit, thread.add_tags, thread.remove_tags = AsyncMock(side_effect=edit), add_tags, remove_tags
		thread.history = history
		return thread

	def message(self, when, bot=False, system=False) :
		return SimpleNamespace(id=5, channel=self.thread, author=SimpleNamespace(id=OTHER, bot=bot), created_at=when,
		                       is_system=lambda : system)

	def hourly(self, days, hours=1) :
		"""Runs the hourly check at this many days after the start."""
		Clock.current = START + timedelta(days=days, hours=hours)
		Nudge.check_forum(self.forum, ForumTransactions().get(FORUM))
		drain()

	def stage(self) :
		return self.posts.get(THREAD).nudge_stage


class TestLadder(NudgeTestCase) :

	def test_each_step_at_the_right_time(self) :
		self.hourly(2)
		self.thread.send.assert_not_awaited()
		self.hourly(3)
		self.assertIn("<@1>", self.thread.send.call_args.args[0])
		self.assertIn("closes in 11 days", self.thread.send.call_args.args[0])
		buttons = [item.custom_id for item in self.thread.send.call_args.kwargs["view"].children]
		self.assertEqual(buttons, [f"fm:post:keep_open:{THREAD}", f"fm:post:solve:{THREAD}"])
		self.hourly(6)
		self.assertEqual(self.thread.send.await_count, 1, "asked once")
		self.assertNotIn(STALE_TAG, self.thread.applied_tags)
		self.hourly(7, hours=2)
		self.assertIn(STALE_TAG, self.thread.applied_tags)
		self.hourly(13)
		self.assertFalse(self.thread.archived)
		self.hourly(14, hours=3)
		self.assertTrue(self.thread.archived)
		self.assertIsNotNone(self.posts.get(THREAD).closed_at)
		sent = self.thread.send.await_count
		self.hourly(40)
		self.assertEqual(self.thread.send.await_count, sent, "a closed post is left alone")

	def test_own_days(self) :
		ForumTransactions().set_settings(FORUM, nudge_ask_days=1, nudge_stale_days=1, nudge_close_days=1)
		for day in (1, 2, 3) :
			self.hourly(day, hours=day)
		self.assertTrue(self.thread.archived)

	def test_never_two_steps_at_once(self) :
		self.hourly(100)
		self.assertEqual(self.stage(), Nudge.ASKED)
		self.hourly(100, hours=2)
		self.assertEqual(self.stage(), Nudge.ASKED)
		self.assertFalse(self.thread.archived)

	def test_off(self) :
		ForumTransactions().set_settings(FORUM, nudge_enabled=False)
		self.hourly(100)
		self.thread.send.assert_not_awaited()

	def test_without_a_stale_tag_it_still_closes(self) :
		self.forum.available_tags = [BUG_TAG]
		for day in (3, 7, 14) :
			self.hourly(day, hours=day)
		self.assertTrue(self.thread.archived)

	def test_missing_permission_doesnt_repeat_the_message(self) :
		self.posts.update(THREAD, nudge_stage=Nudge.STALE, nudged_at=START)
		self.thread.permissions_for = lambda who : discord.Permissions()
		with patch.object(Solved.PermissionNotice, "notify", new=AsyncMock()) as notify :
			self.hourly(7)
			self.hourly(7, hours=2)
		self.assertEqual(notify.await_count, 2)
		self.thread.send.assert_not_awaited()

	def test_posts_from_before_and_the_hourly_limit(self) :
		with engine.begin() as connection :
			connection.execute(sa.text("DELETE FROM forum_threads"))
		self.forum.threads = [self.make_thread(THREAD + i) for i in range(Nudge.MAX_PER_RUN + 5)]
		self.hourly(3)
		asked = lambda : sum(t.send.await_count for t in self.forum.threads)
		self.assertEqual(asked(), Nudge.MAX_PER_RUN)
		self.hourly(3, hours=2)
		self.assertEqual(asked(), Nudge.MAX_PER_RUN + 5)


class TestLeftAlone(NudgeTestCase) :

	def test_skipped_posts(self) :
		for name in ("archived", "locked", "pinned", "solved") :
			with self.subTest(name) :
				self.thread.archived, self.thread.locked = name == "archived", name == "locked"
				self.thread.flags = SimpleNamespace(pinned=name == "pinned")
				self.posts.update(THREAD, solved_at=START if name == "solved" else None)
				self.hourly(5)
				self.assertEqual(self.stage(), 0)
		self.thread.send.assert_not_awaited()

	def test_solved_while_waiting_in_the_queue(self) :
		Clock.current = START + timedelta(days=5)
		Nudge.check_forum(self.forum, ForumTransactions().get(FORUM))
		self.posts.update(THREAD, solved_at=START)
		drain()
		self.thread.send.assert_not_awaited()


class TestReset(NudgeTestCase) :

	def stale(self) :
		self.hourly(3)
		self.hourly(7, hours=2)
		self.assertEqual(self.stage(), Nudge.STALE)

	def test_a_reply_starts_over(self) :
		self.stale()
		replied = START + timedelta(days=8)
		run(ForumThreads(MagicMock()).on_message(self.message(replied)))
		self.assertEqual((self.stage(), self.posts.get(THREAD).last_activity_at), (0, replied))
		self.assertEqual(self.thread.applied_tags, [BUG_TAG])
		self.hourly(10)
		self.assertEqual(self.stage(), 0)
		self.hourly(11)
		self.assertEqual(self.stage(), Nudge.ASKED)

	def test_bots_and_system_messages_dont_count(self) :
		self.stale()
		for message in (self.message(START, bot=True), self.message(START, system=True)) :
			run(ForumThreads(MagicMock()).on_message(message))
		self.assertEqual(self.stage(), Nudge.STALE)

	def test_reply_missed_while_the_bot_was_down(self) :
		self.history = [self.message(START + timedelta(days=9), bot=True), self.message(START + timedelta(days=2))]
		self.hourly(4)
		self.assertEqual(self.stage(), 0)
		self.thread.send.assert_not_awaited()
		self.hourly(5)
		self.assertEqual(self.stage(), Nudge.ASKED)

	def test_keep_open_button(self) :
		self.stale()
		post = self.posts.get(THREAD)
		inter = MagicMock(channel=self.thread, user=SimpleNamespace(id=OTHER, mention="<@3>", bot=False, roles=[],
		                                                            guild_permissions=discord.Permissions()))
		inter.response.send_message, inter.response.edit_message = AsyncMock(), AsyncMock()
		run(Nudge.keep_open(inter, post))
		self.assertEqual(self.stage(), Nudge.STALE)
		inter.response.edit_message.assert_not_awaited()
		inter.user = SimpleNamespace(id=OWNER, mention="<@1>")
		run(Nudge.keep_open(inter, post))
		self.assertEqual(self.stage(), 0)
		self.assertNotIn(STALE_TAG, self.thread.applied_tags)
		self.assertIsNone(inter.response.edit_message.call_args.kwargs["view"])
		context = PostCompanion.CompanionContext(self.thread, post)
		self.assertFalse(PostCompanion._buttons["keep_open"].show(context), "not on the companion message")

	def test_opening_a_closed_post_starts_over(self) :
		self.stale()
		self.hourly(15)
		self.assertTrue(self.thread.archived)
		bot = SimpleNamespace(get_channel=lambda i : self.thread)
		event = SimpleNamespace(thread_id=THREAD, guild_id=GUILD, parent_id=FORUM, data={"thread_metadata" : {"archived" : False}})
		run(ForumThreads(bot).on_raw_thread_update(event))
		drain()
		self.assertEqual(self.stage(), 0)
		self.assertGreater(self.posts.get(THREAD).last_activity_at, START + timedelta(days=100), "the database's now")
		self.assertEqual(self.thread.applied_tags, [BUG_TAG])


class TestSetup(NudgeTestCase) :

	def call(self, *args, **kwargs) :
		from modules.Forums import Forums
		inter = MagicMock()
		inter.response.defer = inter.response.send_message = AsyncMock()
		inter.followup.send = AsyncMock()
		run(Forums.nudge.callback(Forums(MagicMock()), inter, self.forum, *args, **kwargs))
		self.assertTrue(inter.followup.send.call_args.kwargs["ephemeral"])
		return inter.followup.send.call_args.args[0]

	def test_command(self) :
		self.assertIn("no longer", self.call(False))
		self.assertFalse(ForumTransactions().get(FORUM).nudge_enabled)
		self.assertIn("after 5 days", self.call(True, ask_days=5))
		settings = ForumTransactions().get(FORUM)
		self.assertEqual((settings.nudge_enabled, settings.nudge_ask_days, settings.nudge_stale_days, settings.stale_tag_id),
		                 (True, 5, 4, STALE_TAG.id))

	def test_creates_the_tag(self) :
		self.forum.available_tags = []
		self.forum.create_tag = AsyncMock(return_value=SimpleNamespace(id=77, name="Stale"))
		self.call(True)
		self.assertEqual(ForumTransactions().get(FORUM).stale_tag_id, 77)
		self.forum.create_tag = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
		self.assertIn("Manage Channels", self.call(True))
		from modules.Forums import Forums
		self.assertTrue(Forums.nudge.checks)

	def test_migration_adds_missing_columns_only(self) :
		from alembic.migration import MigrationContext
		from alembic.operations import Operations
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		path = os.path.join(root, "alembic", "versions", "a3d1c5e7f902_forum_nudge_columns.py")
		spec = importlib.util.spec_from_file_location("forum_nudge_columns", path)
		migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(migration)
		columns = lambda conn, table : {c["name"] for c in sa.inspect(conn).get_columns(table)}
		with engine.begin() as conn :
			before = columns(conn, "forums"), columns(conn, "forum_threads")
			with Operations.context(MigrationContext.configure(conn)) :
				migration.upgrade()  # after create_all: nothing to do
				migration.downgrade()
				self.assertNotIn("nudge_enabled", columns(conn, "forums"))
				migration.upgrade()
				self.assertEqual((columns(conn, "forums"), columns(conn, "forum_threads")), before)
				migration.downgrade()
				conn.execute(sa.text("DROP TABLE forum_threads"))
				migration.upgrade()  # deployed before create_all made the table
				self.assertFalse(sa.inspect(conn).has_table("forum_threads"), "migrations never create tables")
		settings = ForumTransactions().get(FORUM)
		self.assertEqual((settings.nudge_enabled, settings.nudge_ask_days, settings.nudge_close_days), (False, 3, 7))


if __name__ == "__main__" :
	unittest.main()
