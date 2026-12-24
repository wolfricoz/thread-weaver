"""Tests that posts closed on purpose stay closed (PostThreads.close_post, ForumTaskActions, overhaul item 02-7).

RESTORE_ARCHIVED is on by default and opens archived posts every hour; it must leave alone the ones that were
solved, closed by their owner or closed by a rule. Runs against the test database; Discord is stubbed.
"""
import ast
import asyncio
import glob
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import PostControls  # noqa: E402
from classes.discordcontrollers.forum.ForumTaskActions import ForumTask  # noqa: E402
from classes.discordcontrollers.forum.PostThreads import close_post  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from listeners.ForumThreads import ForumThreads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUILD, FORUM, CLOSED, QUIET = 1001, 10010, 100100, 100101


def run(coro) :
	return asyncio.run(coro)


def make_thread(thread_id, archived=False) :
	thread = MagicMock(spec=discord.Thread, id=thread_id, archived=archived, locked=False)
	thread.guild = SimpleNamespace(id=GUILD)
	thread.edit, thread.send = AsyncMock(), AsyncMock()
	return thread


class TestClosedPosts(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		self.posts = ForumThreadTransactions()
		for thread_id in (CLOSED, QUIET) :
			self.posts.add(thread_id, GUILD, FORUM, 1)
		self.cache = patch.dict(ConfigData().data, {str(GUILD) : {"CLEANUP_ENABLED" : "DISABLED"}})
		self.cache.start()

	def tearDown(self) :
		self.cache.stop()
		drop_bot_database()

	def restored(self) :
		"""The posts the hourly task opens again."""
		archived = [make_thread(CLOSED, archived=True), make_thread(QUIET, archived=True)]

		async def archived_threads(limit=None) :
			for thread in archived :
				yield thread

		guild = SimpleNamespace(id=GUILD, name="G", members=[], member_count=0, threads=[])
		forum = SimpleNamespace(id=FORUM, name="help", guild=guild, threads=[], archived_threads=archived_threads)
		with patch("classes.discordcontrollers.forum.ForumTaskActions.Queue") as queue, self.assertLogs(level="WARNING") :
			run(ForumTask(forum, ForumTransactions().get(FORUM), None).start())
			for call in queue.return_value.add.call_args_list :
				call.args[0].close()
		return [t.id for t in archived if t.edit.called]

	def test_only_quiet_posts_are_restored(self) :
		self.assertEqual(self.restored(), [CLOSED, QUIET])
		by = SimpleNamespace(id=1, mention="<@1>", guild_permissions=discord.Permissions())
		self.assertTrue(run(PostControls.close(make_thread(CLOSED), self.posts.get(CLOSED), by)).ok)
		self.assertEqual(self.restored(), [QUIET])

	def test_opening_it_again_clears_the_mark(self) :
		run(close_post(make_thread(CLOSED), "test"))
		listener = ForumThreads(MagicMock())
		event = lambda archived : SimpleNamespace(thread_id=CLOSED, guild_id=GUILD, parent_id=FORUM, data={"thread_metadata" : {"archived" : archived}})
		run(listener.on_raw_thread_update(event(True)))
		self.assertIsNotNone(self.posts.get(CLOSED).closed_at, "the event of the closing itself")
		with patch("listeners.ForumThreads.Queue"), patch("listeners.ForumThreads.Nudge.on_reopened", new=MagicMock()) :
			run(listener.on_raw_thread_update(event(False)))
		self.assertIsNone(self.posts.get(CLOSED).closed_at)
		self.assertEqual(self.restored(), [CLOSED, QUIET])

	def test_refused_close_leaves_no_mark(self) :
		thread = make_thread(CLOSED)
		thread.edit.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
		with self.assertRaises(discord.Forbidden) :
			run(close_post(thread, "test"))
		self.assertIsNone(self.posts.get(CLOSED).closed_at)

	def test_forum_features_only_close_through_close_post(self) :
		"""A plain edit(archived=True) would be undone within the hour."""
		found = []
		for path in glob.glob(os.path.join(ROOT, "classes", "discordcontrollers", "forum", "*.py")) :
			with open(path, encoding="utf-8") as file :
				for node in ast.walk(ast.parse(file.read())) :
					if isinstance(node, ast.Call) and any(k.arg == "archived" and getattr(k.value, "value", None) is True
					                                      for k in node.keywords) :
						found.append(os.path.basename(path))
		self.assertEqual(found, ["PostThreads.py"])


if __name__ == "__main__" :
	unittest.main()
