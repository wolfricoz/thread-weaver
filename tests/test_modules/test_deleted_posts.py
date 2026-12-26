"""Tests for noticing deleted forum posts and purging their rows (classes/discordcontrollers/forum/DeletedPosts.py).

A row stays for as long as the post exists and goes 180 days after it was deleted, also when that happened while the bot
was offline. Only Discord's own "unknown channel" counts: never the cache, a missing permission or an outage. Runs
against the test database; Discord is stubbed and the queue is drained by hand.
"""
import importlib.util
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError

from database.database import create_bot_database, drop_bot_database, engine

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import DeletedPosts  # noqa: E402
from classes.discordcontrollers.forum.KeepAlive import stays_closed  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.support import RetentionPolicy  # noqa: E402
from database.database import ForumSolveCredits, ForumThreads  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.KeepAliveTransactions import KeepAliveTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.SuggestionTransactions import SuggestionTransactions  # noqa: E402
from listeners.ForumThreads import ForumThreads as ForumListener  # noqa: E402

GUILD, OTHER = 2401, 2402
FORUM, FORUM_2 = 24010, 24011
POST = 240100
MIGRATION = "e4f7a92c3b18_forum_thread_deleted_columns.py"


def http_error(kind, status, code=0) :
	return kind(MagicMock(status=status, reason=""), {"code" : code, "message" : "x"})


GONE = http_error(discord.NotFound, 404, 10003)


class DeletedPostCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		Queue().clear()
		for guild_id in (GUILD, OTHER) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		self.open = set()  # what is in discord.py's cache
		self.guild = self.make_guild(GUILD)
		self.bot = SimpleNamespace(guilds=[self.guild], fetch_channel=AsyncMock(side_effect=GONE))
		self.listener = ForumListener(self.bot)

	def tearDown(self) :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		drop_bot_database()

	def make_guild(self, guild_id, unavailable=False) :
		return SimpleNamespace(id=guild_id, unavailable=unavailable,
		                       get_thread=lambda i : object() if i in self.open else None)

	def add(self, thread_id=POST, forum_id=FORUM, guild_id=GUILD, age=30, **values) -> None :
		"""A post the bot has followed for `age` days."""
		ForumThreadTransactions().add(thread_id, guild_id, forum_id, 7)
		self.change(thread_id, created_at=datetime.now(timezone.utc) - timedelta(days=age), **values)

	def change(self, thread_id=POST, **values) -> None :
		with ForumThreadTransactions().createsession() as session, session.begin() :
			session.execute(sa.update(ForumThreads).where(ForumThreads.thread_id == thread_id).values(**values))

	def row(self, thread_id=POST) -> ForumThreads | None :
		"""The row itself, also of a deleted post."""
		with ForumThreadTransactions().createsession() as session :
			return session.get(ForumThreads, thread_id)

	async def hour(self) -> int :
		"""The hourly look, with everything it queued."""
		asked = DeletedPosts.queue_checks(self.bot)
		while not Queue().empty() :
			await Queue().start()
		return asked

	def purge(self) -> int :
		purge = next(p for p in RetentionPolicy.registered() if p.name == "deleted forum posts")
		return purge.run(purge.days)


class TestEvents(DeletedPostCase) :

	async def test_a_deleted_post_is_marked_and_no_longer_read(self) :
		self.add(closed_at=datetime.now(timezone.utc), solved_at=datetime.now(timezone.utc))
		KeepAliveTransactions().add(POST, GUILD, False, 7)
		SuggestionTransactions().add(POST, GUILD, FORUM, 7)
		with ForumThreadTransactions().createsession() as session, session.begin() :
			session.add(ForumSolveCredits(server_id=GUILD, thread_id=POST, helper_id=8, credited_by=7))
		await self.listener.on_raw_thread_delete(SimpleNamespace(thread_id=POST))
		self.assertIsNotNone(self.row().deleted_at)
		posts = ForumThreadTransactions()
		self.assertEqual((posts.get(POST), posts.for_forum(FORUM), posts.closed_ids(FORUM), posts.solved_ids([POST])),
		                 (None, {}, set(), set()), "everything works as if the row is gone")
		self.assertFalse(stays_closed(POST))
		self.assertEqual((KeepAliveTransactions().for_server(GUILD), SuggestionTransactions().get(POST)), ([], None))
		with ForumThreadTransactions().createsession() as session :
			self.assertEqual(session.scalar(sa.select(sa.func.count()).select_from(ForumSolveCredits)), 1, "credits stay")

	async def test_the_first_time_counts(self) :
		self.add()
		long_ago = datetime.now(timezone.utc) - timedelta(days=100)
		self.change(deleted_at=long_ago)
		await self.listener.on_raw_thread_delete(SimpleNamespace(thread_id=POST))
		self.assertEqual(self.row().deleted_at, long_ago)

	async def test_a_deleted_forum_takes_all_its_posts(self) :
		self.add()
		self.add(POST + 1)
		self.add(POST + 2, FORUM_2)
		SuggestionTransactions().add(POST, GUILD, FORUM, 7)
		await self.listener.on_guild_channel_delete(MagicMock(spec=discord.ForumChannel, id=FORUM))
		await self.listener.on_guild_channel_delete(MagicMock(spec=discord.TextChannel, id=FORUM_2))
		self.assertEqual([self.row(POST + i).deleted_at is not None for i in range(3)], [True, True, False])
		self.assertIsNone(SuggestionTransactions().get(POST))

	async def test_a_failure_leaves_it_for_the_check(self) :
		self.add()
		with patch.object(SuggestionTransactions, "delete", side_effect=OperationalError("x", {}, Exception("down"))) :
			with self.assertRaises(OperationalError) :
				await self.listener.on_raw_thread_delete(SimpleNamespace(thread_id=POST))
		self.assertIsNone(self.row().deleted_at)
		await self.hour()
		self.assertIsNotNone(self.row().deleted_at)


class TestLooking(DeletedPostCase) :

	async def test_a_post_deleted_while_offline_is_found(self) :
		"""Also one that was gone before the bot had this: it was never checked."""
		self.add()
		KeepAliveTransactions().add(POST, GUILD, False, 7)
		SuggestionTransactions().add(POST, GUILD, FORUM, 7)
		self.assertEqual(await self.hour(), 1)
		self.assertAlmostEqual(self.row().deleted_at, datetime.now(timezone.utc), delta=timedelta(minutes=1))
		self.assertEqual((KeepAliveTransactions().for_server(GUILD), SuggestionTransactions().get(POST)), ([], None))
		self.assertEqual(await self.hour(), 0, "it isn't asked about again")

	async def test_open_posts_cost_nothing_and_archived_ones_are_asked_about(self) :
		self.add()
		self.add(POST + 1)
		self.open = {POST}
		self.bot.fetch_channel = AsyncMock(return_value=object())
		self.assertEqual(await self.hour(), 1)
		self.bot.fetch_channel.assert_awaited_once_with(POST + 1)
		for thread_id in (POST, POST + 1) :
			self.assertIsNone(self.row(thread_id).deleted_at)
			self.assertIsNotNone(self.row(thread_id).checked_at)
		self.assertEqual(await self.hour(), 0, "not again this week")
		self.change(POST + 1, checked_at=datetime.now(timezone.utc) - timedelta(days=8))
		self.assertEqual(await self.hour(), 1)

	async def test_a_missing_permission_is_not_a_deleted_post(self) :
		self.add()
		self.bot.fetch_channel.side_effect = http_error(discord.Forbidden, 403, 50001)
		await self.hour()
		self.assertIsNone(self.row().deleted_at)
		self.assertEqual(await self.hour(), 0, "it waits a week, so it doesn't keep others from their turn")

	async def test_an_outage_is_not_a_deleted_post_and_is_tried_again(self) :
		self.add()
		for error in (http_error(discord.DiscordServerError, 503), http_error(discord.NotFound, 404), OSError("no network"),
		              discord.InvalidData("odd"), http_error(discord.HTTPException, 429)) :
			with self.subTest(error=error) :
				self.bot.fetch_channel.side_effect = error
				self.assertEqual(await self.hour(), 1)
				self.assertEqual((self.row().deleted_at, self.row().checked_at), (None, None))

	async def test_only_servers_that_can_be_asked(self) :
		self.add()
		self.add(POST + 1, guild_id=OTHER)
		self.guild.unavailable = True
		self.assertEqual(await self.hour(), 0)
		self.bot.guilds = []
		self.assertEqual(await self.hour(), 0)
		self.bot.fetch_channel.assert_not_awaited()

	async def test_new_posts_wait_a_week(self) :
		self.add(age=6)
		self.assertEqual(await self.hour(), 0)

	async def test_the_checks_are_spread_out(self) :
		for i in range(5) :
			self.add(POST + i)
		self.change(POST, checked_at=datetime.now(timezone.utc) - timedelta(days=20))
		with patch.object(DeletedPosts, "MAX_PER_RUN", 2) :
			self.assertEqual(DeletedPosts.queue_checks(self.bot), 2)
			self.assertEqual((len(Queue().low_priority_queue), len(Queue().get_queue_items())), (2, 2))
			await self.hour()
			found = [i for i in range(5) if self.row(POST + i).deleted_at]
			self.assertEqual(found, [1, 2], "the same two are asked once; those never looked at come first")
			self.assertEqual(self.bot.fetch_channel.await_count, 2)
			await self.hour()
			await self.hour()
		self.assertTrue(all(self.row(POST + i).deleted_at for i in range(5)))

	async def test_a_restart_halfway(self) :
		for i in range(3) :
			self.add(POST + i)
		DeletedPosts.queue_checks(self.bot)
		await Queue().start()
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()  # what a restart does
		self.assertEqual(sum(self.row(POST + i).deleted_at is not None for i in range(3)), 1)
		self.assertEqual(await self.hour(), 2)
		self.assertTrue(all(self.row(POST + i).deleted_at for i in range(3)))

	async def test_the_hourly_task_runs_it(self) :
		from tasks.ForumTask import ForumTask
		self.add()
		cog = ForumTask.__new__(ForumTask)
		cog.bot = self.bot
		with patch("tasks.ForumTask.Modules.is_enabled", return_value=False) :
			await ForumTask.check_forums_task.coro(cog)
			self.assertEqual(len(Queue().low_priority_queue), 1, "also while the module is off")
			with patch.object(ForumThreadTransactions, "to_check", side_effect=OperationalError("x", {}, Exception("down"))), \
					self.assertLogs(level="ERROR") :
				await ForumTask.check_forums_task.coro(cog)


class TestPurge(DeletedPostCase) :

	def test_180_days_after_it_was_deleted(self) :
		now = datetime.now(timezone.utc)
		self.add(POST, deleted_at=now - timedelta(days=180, hours=1))
		self.add(POST + 1, deleted_at=now - timedelta(days=179))
		self.add(POST + 2, age=2000, closed_at=now - timedelta(days=1900))
		self.assertEqual(self.purge(), 1)
		self.assertEqual([self.row(POST + i) is None for i in range(3)], [True, False, False],
		                 "a post that exists is never too old")


class TestMigration(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		spec = importlib.util.spec_from_file_location("forum_deleted", os.path.join(root, "alembic", "versions", MIGRATION))
		self.migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.migration)

	def run_it(self, conn) :
		from alembic.migration import MigrationContext
		from alembic.operations import Operations
		return Operations.context(MigrationContext.configure(conn))

	@staticmethod
	def columns(conn) -> dict :
		return {c["name"] : c for c in sa.inspect(conn).get_columns("forum_threads")}

	def test_on_a_fresh_database_and_on_the_old_schema(self) :
		with engine.begin() as conn, self.run_it(conn) :
			fresh = set(self.columns(conn))
			self.migration.upgrade()
			self.assertEqual(set(self.columns(conn)), fresh, "create_all made them already")
			conn.execute(sa.text("ALTER TABLE forum_threads DROP COLUMN deleted_at, DROP COLUMN checked_at"))
			conn.execute(sa.text("INSERT INTO servers (id, owner, name, member_count, hidden, invite, active) "
			                     "VALUES (1, '', '', 1, false, '', true)"))
			conn.execute(sa.text("INSERT INTO forum_threads (thread_id, server_id, forum_id, owner_id, nudge_stage, staff_locked, "
			                     "sla_alerted) VALUES (5, 1, 2, 3, 0, false, false)"))
			self.migration.upgrade()
			self.assertEqual(set(self.columns(conn)), fresh)
			self.assertTrue(all(self.columns(conn)[name]["nullable"] for name in ("deleted_at", "checked_at")))
			self.assertEqual(conn.execute(sa.text("SELECT thread_id, deleted_at, checked_at FROM forum_threads")).all(),
			                 [(5, None, None)])
			self.migration.upgrade()
			self.migration.downgrade()
			self.assertEqual(fresh - set(self.columns(conn)), {"deleted_at", "checked_at"})

	def test_without_the_table(self) :
		with engine.begin() as conn, self.run_it(conn) :
			conn.execute(sa.text("DROP TABLE forum_threads"))
			self.migration.upgrade()
			self.migration.downgrade()
			self.assertFalse(sa.inspect(conn).has_table("forum_threads"))

	def test_one_head(self) :
		from alembic.config import Config
		from alembic.script import ScriptDirectory
		config = Config()
		config.set_main_option("script_location", os.path.dirname(os.path.dirname(self.migration.__file__)))
		self.assertEqual(len(ScriptDirectory.from_config(config).get_heads()), 1)


if __name__ == "__main__" :
	unittest.main()
