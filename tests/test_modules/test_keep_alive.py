"""Tests for thread keep-alive (classes/discordcontrollers/forum/KeepAlive.py, /keepalive, overhaul item 02-8).

An archived kept-alive thread opens again at once, the free limit holds, and solved posts are not kept alive.
Runs against the test database; Discord is stubbed and the queue is drained by hand.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import KeepAlive, Nudge  # noqa: E402
from classes.discordcontrollers.forum.PostThreads import close_post  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from database.transactions.KeepAliveTransactions import KeepAliveTransactions  # noqa: E402
from listeners.ForumThreads import ForumThreads  # noqa: E402
from modules.KeepAlive import KeepAliveCommands  # noqa: E402

GUILD, FORUM, THREAD, STAFF = 1201, 12010, 120100, 2
NOW = datetime.now(timezone.utc)


def run(coro) :
	return asyncio.run(coro)


def drain() :
	async def go() :
		while not Queue().empty() :
			await Queue().start()

	run(go())


class KeepAliveTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		self.rows = KeepAliveTransactions()
		self.patches = [patch.dict(ConfigData().data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}}),
		                patch.object(AccessControl(), "premium", [])]
		for p in self.patches :
			p.start()
		Queue().clear()
		self.known = {}  # every thread Discord knows, open or archived
		self.forum = MagicMock(spec=discord.ForumChannel, id=FORUM, mention=f"<#{FORUM}>")
		self.guild = SimpleNamespace(id=GUILD, get_channel=lambda i : self.forum if i == FORUM else None,
		                             get_thread=lambda i : next((t for t in self.guild.threads if t.id == i), None))
		self.sync()
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild, get_channel=lambda i : self.guild.get_thread(i),
		                           fetch_channel=AsyncMock(side_effect=lambda i : self.known[i]))
		self.listener = ForumThreads(self.bot)

	def tearDown(self) :
		Queue().clear()
		for p in self.patches :
			p.stop()
		drop_bot_database()

	def sync(self) :
		"""discord.py's cache holds the open threads only."""
		self.guild.threads = [t for t in self.known.values() if not t.archived]
		self.forum.threads = self.guild.threads

	def thread(self, thread_id=THREAD, archived=False, archived_at=NOW) :
		thread = MagicMock(spec=discord.Thread, id=thread_id, parent_id=FORUM, archived=archived, locked=False,
		                   mention=f"<#{thread_id}>", archive_timestamp=archived_at)
		thread.guild, thread.parent = self.guild, self.forum

		async def edit(**changes) :
			thread.archived = changes.get("archived", thread.archived)
			self.sync()

		thread.edit = AsyncMock(side_effect=edit)
		self.known[thread_id] = thread
		self.sync()
		return thread

	def archive(self, thread) :
		"""Discord archives the thread and tells the bot."""
		thread.archived = True
		self.sync()
		run(self.listener.on_raw_thread_update(self.event(thread)))
		drain()

	def event(self, thread) :
		return SimpleNamespace(thread_id=thread.id, guild_id=GUILD, parent_id=FORUM,
		                       data={"thread_metadata" : {"archived" : thread.archived}})

	def call(self, name, *args, channel=None, **kwargs) :
		inter = MagicMock(guild=self.guild, channel=channel, user=SimpleNamespace(id=STAFF))
		inter.response.defer, inter.response.send_message, inter.followup.send = AsyncMock(), AsyncMock(), AsyncMock()
		run(getattr(KeepAliveCommands, name).callback(KeepAliveCommands(self.bot), inter, *args, **kwargs))
		calls = inter.response.send_message.call_args_list + inter.followup.send.call_args_list
		self.assertTrue(all(c.kwargs["ephemeral"] for c in calls))
		return "\n".join(c.args[0] for c in calls)


class TestArchived(KeepAliveTestCase) :

	def test_opens_again_at_once(self) :
		kept, other = self.thread(), self.thread(THREAD + 1)
		self.rows.add(THREAD, GUILD, False, STAFF)
		self.archive(kept)
		self.archive(other)
		self.assertFalse(kept.archived)
		self.assertTrue(other.archived)

	def test_every_thread_in_a_channel(self) :
		self.rows.add(FORUM, GUILD, True, STAFF)
		thread = self.thread()
		self.archive(thread)
		self.assertFalse(thread.archived)

	def test_solved_and_closed_posts_stay_closed(self) :
		thread = self.thread()
		self.rows.add(THREAD, GUILD, False, STAFF)
		posts = ForumThreadTransactions()
		posts.add(THREAD, GUILD, FORUM, 1)
		posts.update(THREAD, solved_at=NOW)
		self.archive(thread)
		self.assertTrue(thread.archived)
		posts.update(THREAD, solved_at=None)
		thread.archived = False

		async def edit(**changes) :
			"""Discord's event arrives before the answer to the edit."""
			thread.archived = True
			self.sync()
			await self.listener.on_raw_thread_update(self.event(thread))
			while not Queue().empty() :
				await Queue().start()

		thread.edit = AsyncMock(side_effect=edit)
		run(close_post(thread, "Closed by its owner"))
		self.assertTrue(thread.archived)
		self.assertEqual(thread.edit.await_count, 1)

	def test_module_off(self) :
		thread = self.thread()
		self.rows.add(THREAD, GUILD, False, STAFF)
		with patch.object(Modules, "is_enabled", return_value=False) :
			self.archive(thread)
		self.assertTrue(thread.archived)

	def test_free_limit_holds_when_premium_ends(self) :
		threads = [self.thread(THREAD + i) for i in range(KeepAlive.FREE_LIMIT + 1)]
		for thread in threads :
			self.rows.add(thread.id, GUILD, False, STAFF)
		self.archive(threads[0])
		self.assertTrue(threads[0].archived, "25 others are still open")
		self.archive(threads[1])
		self.assertFalse(threads[1].archived)
		with patch.object(AccessControl(), "premium", [GUILD]) :
			self.archive(threads[0])
		self.assertFalse(threads[0].archived)

	def test_servers_thread_limit(self) :
		thread = self.thread()
		self.rows.add(THREAD, GUILD, False, STAFF)
		with patch.object(KeepAlive, "SERVER_LIMIT", 0) :
			self.archive(thread)
		self.assertTrue(thread.archived)

	def test_missing_permission(self) :
		thread = self.thread()
		thread.edit.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		self.rows.add(THREAD, GUILD, False, STAFF)
		with patch.object(KeepAlive.PermissionNotice, "notify", new=AsyncMock()) as notify :
			self.archive(thread)
		self.assertEqual(notify.call_args.kwargs["missing"], ["manage_threads"])


class TestSweep(KeepAliveTestCase) :

	def sweep(self) :
		KeepAlive.queue_sweep(self.bot, self.guild)
		drain()

	def test_catches_what_was_missed(self) :
		thread = self.thread(archived=True)
		self.rows.add(THREAD, GUILD, False, STAFF)
		self.sweep()
		self.assertFalse(thread.archived)
		self.bot.fetch_channel.reset_mock()
		self.sweep()
		self.bot.fetch_channel.assert_not_awaited()

	def test_channel_doesnt_dig_up_old_threads(self) :
		self.rows.add(FORUM, GUILD, True, STAFF)
		new = self.thread(THREAD, archived=True, archived_at=NOW + timedelta(hours=1))
		old = self.thread(THREAD + 1, archived=True, archived_at=NOW - timedelta(days=30))

		async def archived_threads(limit=None) :
			for thread in (new, old) :
				yield thread

		self.forum.archived_threads = archived_threads
		self.sweep()
		self.assertEqual((new.archived, old.archived), (False, True))

	def test_nothing_queued_without_entries(self) :
		KeepAlive.queue_sweep(self.bot, self.guild)
		self.assertTrue(Queue().empty())


class TestCommands(KeepAliveTestCase) :

	def test_add_here_opens_an_archived_thread(self) :
		thread = self.thread(archived=True)
		self.assertIn("now stays open", self.call("add", channel=thread))
		self.assertFalse(thread.archived)
		self.assertIn("already", self.call("add", thread))

	def test_free_limit(self) :
		for i in range(KeepAlive.FREE_LIMIT - 1) :
			self.rows.add(THREAD + 100 + i, GUILD, False, STAFF)
		threads = [self.thread(THREAD + i) for i in range(2)]
		self.assertIn("would add 2", self.call("add", self.forum))
		self.assertIn("now stays open", self.call("add", threads[0]))
		self.assertIn("Premium has no limit", self.call("add", threads[1]))
		with patch.object(AccessControl(), "premium", [GUILD]) :
			self.assertIn("now stays open", self.call("add", threads[1]))
			self.assertIn("now stay open", self.call("add", self.forum))

	def test_solved_or_covered_by_its_channel(self) :
		thread = self.thread()
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, 1)
		ForumThreadTransactions().update(THREAD, solved_at=NOW)
		self.assertIn("solved or closed", self.call("add", thread))
		ForumThreadTransactions().update(THREAD, solved_at=None)
		self.rows.add(FORUM, GUILD, True, STAFF)
		self.assertIn("Every thread in", self.call("add", thread))

	def test_remove_and_list(self) :
		self.assertIn("Nothing", self.call("list"))
		self.rows.add(THREAD, GUILD, False, STAFF)
		ForumTransactions().add(FORUM + 1, GUILD + 1, "Other")
		self.rows.add(5, GUILD + 1, False, STAFF)
		self.assertIn(f"<#{THREAD}>", self.call("list"))
		self.assertNotIn("<#5>", self.call("list"))
		self.assertIn("isn't on", self.call("remove", target_id="5"))
		self.assertEqual(len(self.rows.for_server(GUILD + 1)), 1, "another server's entry stays")
		self.assertIn("no longer", self.call("remove", target_id=str(THREAD)))
		self.assertTrue(all(c.checks for c in KeepAliveCommands(self.bot).get_app_commands()))

	def test_deleted_threads_and_channels_are_forgotten(self) :
		self.rows.add(THREAD, GUILD, False, STAFF)
		self.rows.add(FORUM, GUILD, True, STAFF)
		run(self.listener.on_raw_thread_delete(SimpleNamespace(thread_id=THREAD)))
		run(KeepAliveCommands(self.bot).on_guild_channel_delete(self.forum))
		self.assertEqual(self.rows.for_server(GUILD), [])


class TestNudge(KeepAliveTestCase) :

	def test_kept_alive_posts_are_not_nudged(self) :
		thread = self.thread()
		thread.flags = SimpleNamespace(pinned=False)
		ForumTransactions().set_settings(FORUM, nudge_enabled=True)
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, 1)
		ForumThreadTransactions().update(THREAD, last_activity_at=NOW - timedelta(days=30))
		self.forum.guild = self.guild
		check = lambda : Nudge.check_forum(self.forum, ForumTransactions().get(FORUM))
		with patch.object(Nudge, "step", new=MagicMock()), patch.object(Nudge, "Queue") :
			self.assertEqual(check(), 1)
		self.rows.add(THREAD, GUILD, False, STAFF)
		self.assertEqual(check(), 0)
		self.rows.remove(THREAD)
		self.rows.add(FORUM, GUILD, True, STAFF)
		self.assertEqual(check(), 0)


if __name__ == "__main__" :
	unittest.main()
