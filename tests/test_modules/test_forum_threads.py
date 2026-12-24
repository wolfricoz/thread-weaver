"""Tests for post state and the companion message (views/forum/PostCompanion.py, overhaul item 02-1).

A new post gets one companion message; its buttons still work after a restart; the post's row is created.
Runs against the test database; Discord is stubbed.
"""
import ast
import asyncio
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.kernel import Modules  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from views.forum import PostCompanion  # noqa: E402
from views.forum.PostCompanion import CompanionButton  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUILD, FORUM, THREAD, OWNER = 401, 4010, 40100, 7


def run(coro) :
	return asyncio.run(coro)


class FakeThread :

	def __init__(self, thread_id=THREAD) :
		self.id = thread_id
		self.guild = SimpleNamespace(id=GUILD)
		self.parent_id = FORUM
		self.sent = []
		self.messages = {}

	async def send(self, content=None, embed=None, view=None, files=None) :
		message = MagicMock(id=900 + len(self.sent), content=content, view=view)
		message.edit = AsyncMock()
		message.delete = AsyncMock()
		self.sent.append(message)
		self.messages[message.id] = message
		return message

	async def fetch_message(self, message_id) :
		if message_id not in self.messages :
			raise discord.NotFound(MagicMock(status=404), "Unknown Message")
		return self.messages[message_id]


def interaction() :
	return SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock(), is_done=lambda : False),
	                       followup=SimpleNamespace(send=AsyncMock()))


class CompanionTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(GUILD, "owner", "Companion test", 10, None)
		config = ConfigData()
		self.cache = patch.dict(config.data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}})
		self.cache.start()
		self.saved = dict(PostCompanion._sections), dict(PostCompanion._buttons)
		PostCompanion._sections.clear()
		PostCompanion._buttons.clear()
		self.clicks = []

		async def clicked(inter, post) :
			self.clicks.append(post.thread_id)

		self.clicked = clicked

	def tearDown(self) :
		PostCompanion._sections.clear()
		PostCompanion._buttons.clear()
		PostCompanion._sections.update(self.saved[0])
		PostCompanion._buttons.update(self.saved[1])
		self.cache.stop()
		drop_bot_database()

	def add_text(self, text="Similar posts: none") :
		async def section(context) :
			return text

		PostCompanion.add_section("note", section)


class TestTransactions(CompanionTestCase) :

	def test_add_is_once_per_post(self) :
		first = ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		again = ForumThreadTransactions().add(THREAD, GUILD, FORUM, 99)
		self.assertEqual((first.owner_id, again.owner_id), (OWNER, OWNER))
		self.assertEqual((first.nudge_stage, first.staff_locked, first.sla_alerted), (0, False, False))

	def test_update_only_known_columns(self) :
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		self.assertTrue(ForumThreadTransactions().update(THREAD, owner_id=8))
		self.assertEqual(ForumThreadTransactions().get(THREAD).owner_id, 8)
		with self.assertRaises(ValueError) :
			ForumThreadTransactions().update(THREAD, server_id=1)

	def test_server_removal_takes_its_posts(self) :
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		ServerTransactions().delete_permanent(GUILD)
		self.assertIsNone(ForumThreadTransactions().get(THREAD))


class TestStart(CompanionTestCase) :

	def test_nothing_to_show_tracks_but_posts_nothing(self) :
		thread = FakeThread()
		self.assertIsNone(run(PostCompanion.start(thread, OWNER)))
		self.assertEqual(thread.sent, [])
		self.assertEqual(ForumThreadTransactions().get(THREAD).owner_id, OWNER)

	def test_one_companion_message_per_post(self) :
		self.add_text()
		PostCompanion.add_button("ping", "Ping", self.clicked)
		thread = FakeThread()
		message = run(PostCompanion.start(thread, OWNER))
		self.assertEqual(message.content, "Similar posts: none")
		self.assertEqual([item.custom_id for item in message.view.children], [f"fm:post:ping:{THREAD}"])
		self.assertEqual(ForumThreadTransactions().get(THREAD).companion_message_id, message.id)
		self.assertIsNone(run(PostCompanion.start(thread, OWNER)), "a second start doesn't post again")
		self.assertEqual(len(thread.sent), 1)

	def test_buttons_follow_show_and_order(self) :
		PostCompanion.add_button("second", "Second", self.clicked, order=20)
		PostCompanion.add_button("first", "First", self.clicked, order=10)
		PostCompanion.add_button("hidden", "Hidden", self.clicked, show=lambda context : context.post.solved_at)
		message = run(PostCompanion.start(FakeThread(), OWNER))
		self.assertEqual([item.item.label for item in message.view.children], ["First", "Second"])

	def test_a_broken_section_is_skipped(self) :
		async def broken(context) :
			raise RuntimeError("boom")

		PostCompanion.add_section("broken", broken, order=1)
		self.add_text("still here")
		with self.assertLogs(level="ERROR") :
			message = run(PostCompanion.start(FakeThread(), OWNER))
		self.assertEqual(message.content, "still here")

	def test_bad_action_name(self) :
		with self.assertRaises(ValueError) :
			PostCompanion.add_button("Mark Solved", "x", self.clicked)


class TestButtons(CompanionTestCase) :

	def restored(self, custom_id) :
		"""What discord.py does after a restart: rebuild the item from the clicked button's custom id."""
		match = re.fullmatch(PostCompanion.TEMPLATE, custom_id)
		button = discord.ui.Button(label="Ping", custom_id=custom_id)
		return run(CompanionButton.from_custom_id(interaction(), button, match))

	def test_click_after_restart_reaches_the_feature(self) :
		PostCompanion.add_button("ping", "Ping", self.clicked)
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		item = self.restored(f"fm:post:ping:{THREAD}")
		self.assertEqual((item.action, item.thread_id), ("ping", THREAD))
		run(item.callback(interaction()))
		self.assertEqual(self.clicks, [THREAD])

	def test_unknown_action_or_post(self) :
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		inter = interaction()
		run(self.restored(f"fm:post:gone:{THREAD}").callback(inter))
		self.assertIn("doesn't do anything", inter.response.send_message.call_args.args[0])
		PostCompanion.add_button("ping", "Ping", self.clicked)
		inter = interaction()
		run(self.restored("fm:post:ping:123").callback(inter))
		self.assertIn("no longer tracks", inter.response.send_message.call_args.args[0])
		self.assertEqual(self.clicks, [])

	def test_module_off(self) :
		PostCompanion.add_button("ping", "Ping", self.clicked)
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		ConfigData().data[str(GUILD)] = {}
		inter = interaction()
		with patch.object(ConfigData(), "load_guild") :
			run(self.restored(f"fm:post:ping:{THREAD}").callback(inter))
		self.assertIn("module is off", inter.response.send_message.call_args.args[0])
		self.assertEqual(self.clicks, [])

	def test_failing_feature_is_reported(self) :
		async def broken(inter, post) :
			raise RuntimeError("boom")

		PostCompanion.add_button("ping", "Ping", broken)
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		inter = interaction()
		with self.assertLogs(level="ERROR") :
			run(self.restored(f"fm:post:ping:{THREAD}").callback(inter))
		self.assertIn("Something went wrong", inter.response.send_message.call_args.args[0])

	def test_failure_after_answering_stays_private(self) :
		async def broken(inter, post) :
			raise RuntimeError("boom")

		PostCompanion.add_button("ping", "Ping", broken)
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		inter = interaction()
		inter.response.is_done = lambda : True
		with self.assertLogs(level="ERROR") :
			run(self.restored(f"fm:post:ping:{THREAD}").callback(inter))
		self.assertTrue(inter.followup.send.call_args.kwargs["ephemeral"])
		inter.response.send_message.assert_not_awaited()

	def test_registered_at_boot(self) :
		with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as file :
			tree = ast.parse(file.read())
		hook = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == "setup_hook")
		calls = {ast.unparse(node) for node in ast.walk(hook) if isinstance(node, ast.Call)}
		self.assertIn("bot.add_dynamic_items(CompanionButton)", calls)


class TestRefresh(CompanionTestCase) :

	def test_edits_the_message(self) :
		self.add_text("before")
		thread = FakeThread()
		message = run(PostCompanion.start(thread, OWNER))
		self.add_text("after")
		self.assertIs(run(PostCompanion.refresh(thread)), message)
		self.assertEqual(message.edit.call_args.kwargs["content"], "after")

	def test_posts_again_when_deleted(self) :
		self.add_text()
		thread = FakeThread()
		first = run(PostCompanion.start(thread, OWNER))
		del thread.messages[first.id]
		second = run(PostCompanion.refresh(thread))
		self.assertNotEqual(first.id, second.id)
		self.assertEqual(ForumThreadTransactions().get(THREAD).companion_message_id, second.id)


class TestListeners(CompanionTestCase) :

	def test_new_post_gets_the_companion(self) :
		from classes.automod.Engine import Verdict
		from listeners.ThreadAutoMod import ThreadAutoMod
		cog = ThreadAutoMod(MagicMock())
		cog.send_reminder = MagicMock(return_value="reminder")
		for result, tracked, expected in ((True, True, 1), (None, True, 1), (False, True, 0), (True, False, 0)) :
			with self.subTest(result=result, tracked=tracked), \
					patch("listeners.ThreadAutoMod.AutoMod") as automod, \
					patch("listeners.ThreadAutoMod.Engine.check", new=AsyncMock(return_value=Verdict(result is False, forum=result))), \
					patch("listeners.ThreadAutoMod.Queue") as queue, \
					patch("listeners.ThreadAutoMod.TagRules.on_new_post", new=MagicMock()), \
					patch("listeners.ThreadAutoMod.Templates.begin") as begin, \
					patch("listeners.ThreadAutoMod.PostCompanion.start", new=MagicMock(return_value="start")) as start, \
					patch.object(ConfigData(), "is_ignored", return_value=False) :
				automod.return_value.is_enabled.return_value = tracked
				thread = MagicMock(spec=discord.Thread, id=THREAD, guild=SimpleNamespace(id=GUILD))
				thread.parent = MagicMock(spec=discord.ForumChannel)
				starter = SimpleNamespace(id=THREAD, channel=thread, guild=thread.guild, author=SimpleNamespace(id=OWNER))
				run(cog.on_message(starter))
				self.assertEqual(start.call_count, expected)
				self.assertEqual(begin.call_count, expected)
				if expected :
					start.assert_called_with(thread, OWNER)
					self.assertIn("start", [call.args[0] for call in queue.return_value.add.call_args_list])

	def test_deleted_post_loses_its_row(self) :
		from listeners.ForumThreads import ForumThreads
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		run(ForumThreads(MagicMock()).on_raw_thread_delete(SimpleNamespace(thread_id=THREAD)))
		self.assertIsNone(ForumThreadTransactions().get(THREAD))


if __name__ == "__main__" :
	unittest.main()
