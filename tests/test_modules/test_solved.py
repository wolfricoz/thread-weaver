"""Tests for the solved workflow (classes/discordcontrollers/forum/Solved.py, modules/Solved.py, item 02-2).

Marking solved tags, credits and closes after the grace period; reopening undoes it; only allowed people can do it.
Runs against the test database; Discord is stubbed.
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

from classes.discordcontrollers.forum import Solved  # noqa: E402
from classes.kernel import Modules, Scheduler  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ForumCreditTransactions import ForumCreditTransactions  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from database.transactions.ScheduledActionTransactions import ScheduledActionTransactions  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from views.forum import PostCompanion  # noqa: E402

GUILD, FORUM, THREAD = 501, 5010, 50100
OWNER, STAFF, HELPER, OTHER, BOT = 1, 2, 3, 4, 5
HELPER_ROLE = 77


def run(coro) :
	return asyncio.run(coro)


def member(user_id, staff=False, roles=(), bot=False) :
	perms = discord.Permissions(manage_messages=staff)
	return SimpleNamespace(id=user_id, bot=bot, guild=SimpleNamespace(id=GUILD), guild_permissions=perms,
	                       roles=[SimpleNamespace(id=r) for r in roles], mention=f"<@{user_id}>")


def make_forum(tags=("Solved",)) :
	forum = MagicMock(spec=discord.ForumChannel)
	forum.id = FORUM
	forum.available_tags = [SimpleNamespace(id=600 + i, name=name) for i, name in enumerate(tags)]
	forum.get_tag = lambda tag_id : next((t for t in forum.available_tags if t.id == tag_id), None)
	return forum


def make_thread(forum=None, applied=()) :
	thread = MagicMock(spec=discord.Thread)
	thread.id = THREAD
	thread.guild = SimpleNamespace(id=GUILD, get_thread=lambda i : None if thread.archived else thread)
	thread.parent = forum if forum is not None else make_forum()
	thread.applied_tags = list(applied)
	thread.archived = False
	thread.locked = False
	thread.send = AsyncMock(return_value=MagicMock(id=999))
	thread.add_tags = AsyncMock()
	thread.remove_tags = AsyncMock()
	thread.edit = AsyncMock()
	return thread


class SolvedTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		config = ConfigData()
		self.cache = patch.dict(config.data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED",
		                                                   ConfigMapping.FORUM_HELPER_ROLE : str(HELPER_ROLE)}})
		self.cache.start()
		self.refresh = patch.object(PostCompanion, "refresh", new=AsyncMock())
		self.refresh.start()
		self.notice = patch.object(Solved.PermissionNotice, "notify", new=AsyncMock())
		self.notice.start()
		Queue().clear()
		Scheduler._queued.clear()

	def tearDown(self) :
		self.notice.stop()
		self.refresh.stop()
		self.cache.stop()
		Queue().clear()
		drop_bot_database()

	def post(self) :
		return ForumThreadTransactions().get(THREAD)


class TestWhoCan(SolvedTestCase) :

	def test_mark_and_reopen(self) :
		post = self.post()
		people = {"owner" : member(OWNER), "staff" : member(STAFF, staff=True),
		          "helper" : member(HELPER, roles=[HELPER_ROLE]), "other" : member(OTHER)}
		self.assertEqual({k for k, m in people.items() if Solved.can_mark(m, post)}, {"owner", "staff", "helper"})
		self.assertEqual({k for k, m in people.items() if Solved.can_reopen(m, post)}, {"owner", "staff"})

	def test_handed_over_owner(self) :
		ForumThreadTransactions().update(THREAD, owner_id=OTHER)
		self.assertTrue(Solved.can_mark(member(OTHER), self.post()))
		self.assertFalse(Solved.can_mark(member(OWNER), self.post()))


class TestSolve(SolvedTestCase) :

	def test_marks_credits_tags_and_schedules_the_close(self) :
		thread = make_thread()
		helpers = [member(HELPER), member(OTHER), member(BOT, bot=True), member(OWNER), member(HELPER)]
		before = datetime.now(timezone.utc)
		outcome = run(Solved.solve(thread, self.post(), member(STAFF, staff=True), helpers))
		self.assertTrue(outcome.done)
		post = self.post()
		self.assertEqual(post.solved_by, STAFF)
		self.assertIsNotNone(post.solved_at)
		self.assertEqual(ForumCreditTransactions().for_thread(THREAD), [HELPER, OTHER])
		self.assertTrue(any("weren't credited" in note for note in outcome.notes))
		thread.add_tags.assert_awaited_once()
		self.assertEqual(thread.add_tags.call_args.args[0].name, "Solved")
		message = thread.send.call_args.args[0]
		self.assertIn("Marked solved by <@2>", message)
		self.assertIn("<@3>, <@4>", message)
		[close] = Scheduler.pending(GUILD, Solved.CLOSE_KIND)
		self.assertEqual(close.target_id, THREAD)
		self.assertAlmostEqual((close.run_at - before).total_seconds(), 3600, delta=60)
		PostCompanion.refresh.assert_awaited_with(thread)

	def test_already_solved(self) :
		with patch.object(Solved.Counters, "bump") as bump :
			run(Solved.solve(make_thread(), self.post(), member(OWNER), []))
			again = run(Solved.solve(make_thread(), self.post(), member(OWNER), []))
		bump.assert_called_once_with(GUILD, Solved.Counters.Metric.SOLVED_POSTS)
		self.assertFalse(again.done)
		self.assertEqual(len(Scheduler.pending(GUILD, Solved.CLOSE_KIND)), 1)

	def test_chosen_tag_wins(self) :
		forum = make_forum(("Solved", "Answered"))
		ForumTransactions().set_settings(FORUM, solved_tag_id=601)
		self.assertEqual(Solved.solved_tag(forum).name, "Answered")

	def test_no_tag_tells_staff_only(self) :
		staff = run(Solved.solve(make_thread(make_forum(("Bug",))), self.post(), member(STAFF, staff=True), []))
		self.assertTrue(any("/forum solved" in note for note in staff.notes))
		ForumThreadTransactions().update(THREAD, solved_at=None)
		owner = run(Solved.solve(make_thread(make_forum(("Bug",))), self.post(), member(OWNER), []))
		self.assertEqual(owner.notes, [])

	def test_tag_limit(self) :
		applied = [SimpleNamespace(id=i, name=str(i)) for i in range(5)]
		thread = make_thread(applied=applied)
		outcome = run(Solved.solve(thread, self.post(), member(OWNER), []))
		thread.add_tags.assert_not_awaited()
		self.assertTrue(any("5 tags" in note for note in outcome.notes))

	def test_missing_permission(self) :
		thread = make_thread()
		thread.add_tags.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
		outcome = run(Solved.solve(thread, self.post(), member(OWNER), []))
		self.assertTrue(outcome.done)
		Solved.PermissionNotice.notify.assert_awaited()
		self.assertTrue(any("Manage Threads" in note for note in outcome.notes))


class TestGracePeriod(SolvedTestCase) :

	def bot_with(self, thread) :
		return SimpleNamespace(get_channel=lambda channel_id : thread if channel_id == THREAD else None)

	def drain(self) :
		async def go() :
			while not Queue().empty() :
				await Queue().start()

		run(go())

	def test_closes_after_an_hour_through_the_scheduler(self) :
		thread = make_thread()
		run(Solved.solve(thread, self.post(), member(OWNER), []))
		# As after a restart: the cog registers its handler again; the timer is in the database.
		Scheduler.register(Solved.CLOSE_KIND, lambda action : Solved.close_after_grace(self.bot_with(thread), action))
		now = datetime.now(timezone.utc)
		self.assertEqual(Scheduler.run_due(now + timedelta(minutes=59)), 0)
		self.assertEqual(Scheduler.run_due(now + timedelta(minutes=61)), 1)
		self.drain()
		thread.edit.assert_awaited_once()
		self.assertEqual(thread.edit.call_args.kwargs, {"archived" : True, "locked" : False,
		                                                "reason" : "Solved: grace period over"})

	def test_locks_when_the_forum_says_so(self) :
		ForumTransactions().set_settings(FORUM, lock_on_solve=True)
		thread = make_thread()
		ForumThreadTransactions().update(THREAD, solved_at=datetime.now(timezone.utc))
		action = Scheduler.Action(1, GUILD, Solved.CLOSE_KIND, THREAD, datetime.now(timezone.utc))
		run(Solved.close_after_grace(self.bot_with(thread), action))
		self.assertTrue(thread.edit.call_args.kwargs["locked"])

	def test_reopened_post_isnt_closed(self) :
		thread = make_thread()
		action = Scheduler.Action(1, GUILD, Solved.CLOSE_KIND, THREAD, datetime.now(timezone.utc))
		run(Solved.close_after_grace(self.bot_with(thread), action))
		thread.edit.assert_not_awaited()


class TestReopen(SolvedTestCase) :

	def test_undoes_everything(self) :
		thread = make_thread()
		run(Solved.solve(thread, self.post(), member(OWNER), [member(HELPER)]))
		thread.applied_tags = [thread.parent.available_tags[0]]
		thread.archived = True
		outcome = run(Solved.reopen(thread, self.post(), member(OWNER)))
		self.assertTrue(outcome.done)
		self.assertIsNone(self.post().solved_at)
		self.assertEqual(ForumCreditTransactions().for_thread(THREAD), [])
		self.assertEqual(Scheduler.pending(GUILD, Solved.CLOSE_KIND), [])
		thread.remove_tags.assert_awaited_once()
		self.assertEqual(thread.edit.call_args.kwargs["archived"], False)
		self.assertEqual(thread.edit.call_args.kwargs["locked"], False)
		self.assertIn("Reopened by <@1>", thread.send.call_args.args[0])

	def test_staff_lock_holds(self) :
		thread = make_thread()
		run(Solved.solve(thread, self.post(), member(OWNER), []))
		ForumThreadTransactions().update(THREAD, staff_locked=True)
		thread.archived, thread.locked = True, True
		run(Solved.reopen(thread, self.post(), member(OWNER)))
		self.assertTrue(thread.edit.call_args.kwargs["locked"])

	def test_not_solved(self) :
		self.assertFalse(run(Solved.reopen(make_thread(), self.post(), member(OWNER))).done)


class TestCommandsAndButtons(SolvedTestCase) :

	def setUp(self) :
		super().setUp()
		from modules.Solved import SolvedPosts
		self.saved = dict(PostCompanion._buttons), dict(Scheduler._handlers)
		self.cog = SolvedPosts(MagicMock())

	def tearDown(self) :
		PostCompanion._buttons.clear()
		PostCompanion._buttons.update(self.saved[0])
		Scheduler._handlers.clear()
		Scheduler._handlers.update(self.saved[1])
		super().tearDown()

	def interaction(self, user, channel=None) :
		inter = MagicMock()
		inter.user = user
		inter.channel = channel or make_thread()
		inter.channel_id = THREAD
		inter.response.send_message = AsyncMock()
		inter.response.defer = AsyncMock()
		inter.followup.send = AsyncMock()
		return inter

	def test_buttons_follow_the_state(self) :
		context = PostCompanion.CompanionContext(make_thread(), self.post())
		shown = [b.action for b in PostCompanion._buttons.values() if b.show is None or b.show(context)]
		self.assertIn("solve", shown)
		self.assertNotIn("reopen", shown)
		ForumThreadTransactions().update(THREAD, solved_at=datetime.now(timezone.utc))
		context = PostCompanion.CompanionContext(make_thread(), self.post())
		shown = [b.action for b in PostCompanion._buttons.values() if b.show is None or b.show(context)]
		self.assertEqual([a for a in shown if a in ("solve", "reopen")], ["reopen"])
		self.assertIn(Solved.CLOSE_KIND, Scheduler._handlers)

	def test_others_are_refused(self) :
		inter = self.interaction(member(OTHER))
		run(self.cog.start_solve(inter, self.post()))
		self.assertIn("Only the post's author", inter.response.send_message.call_args.args[0])
		ForumThreadTransactions().update(THREAD, solved_at=datetime.now(timezone.utc))
		inter = self.interaction(member(HELPER, roles=[HELPER_ROLE]))
		run(self.cog.reopen_post(inter, self.post()))
		self.assertIn("Only the post's author and staff", inter.response.send_message.call_args.args[0])

	def test_mark_solved_opens_the_picker_then_solves(self) :
		from views.forum.HelperSelect import HelperSelect
		inter = self.interaction(member(OWNER))
		run(self.cog.start_solve(inter, self.post()))
		view = inter.response.send_message.call_args.kwargs["view"]
		self.assertIsInstance(view, HelperSelect)
		view.helpers = [member(HELPER)]
		confirm = self.interaction(member(OWNER), channel=view.thread)
		confirm.edit_original_response = AsyncMock()
		run(view.confirm.callback(confirm))
		self.assertIsNotNone(self.post().solved_at)
		self.assertEqual(ForumCreditTransactions().for_thread(THREAD), [HELPER])
		self.assertIn("Marked solved", confirm.edit_original_response.call_args.kwargs["content"])

	def test_slash_command_outside_a_post(self) :
		inter = self.interaction(member(OWNER))
		inter.channel_id = 123
		run(self.cog.solved.callback(self.cog, inter))
		self.assertIn("inside a forum post", inter.response.send_message.call_args.args[0])


class TestSetupCommand(SolvedTestCase) :

	def run_setup(self, forum, confirm, lock=None) :
		from modules import Forums as module
		inter = MagicMock()
		inter.guild.get_channel = lambda channel_id : forum if channel_id == FORUM else None
		sent = []

		async def followup(content=None, view=None, ephemeral=False) :
			self.assertTrue(ephemeral, "setup replies are private")
			sent.append(content)
			if view :
				view.result = confirm
				view.stop()

		inter.followup.send = followup
		# As Discord does, the picker returns a partial channel: an id and a name, no tags.
		picked = [SimpleNamespace(id=FORUM, name="Help"), SimpleNamespace(id=999, name="Not set up")]
		with patch.object(module.ForumController, "select_forums", new=AsyncMock(return_value=(picked, inter))) :
			run(module.Forums.solved_settings.callback(module.Forums(MagicMock()), inter, lock))
		return sent

	def test_uses_the_existing_tag(self) :
		sent = self.run_setup(make_forum(("Bug", "Solved")), confirm=None, lock=True)
		settings = ForumTransactions().get(FORUM)
		self.assertEqual((settings.solved_tag_id, settings.lock_on_solve), (601, True))
		self.assertEqual(len(sent), 1)
		self.assertIn("**Solved**", sent[0])

	def test_creates_a_missing_tag_only_after_confirming(self) :
		for confirm in (False, True) :
			with self.subTest(confirm=confirm) :
				forum = make_forum(("Bug",))
				forum.mention = "#help"
				forum.create_tag = AsyncMock(return_value=SimpleNamespace(id=777, name="Solved"))
				sent = self.run_setup(forum, confirm=confirm)
				self.assertIn("Create one in each?", sent[0])
				self.assertEqual(forum.create_tag.await_count, int(confirm))
				self.assertEqual(ForumTransactions().get(FORUM).solved_tag_id, 777 if confirm else None)


class TestMigration(SolvedTestCase) :

	def test_adds_the_columns_once(self) :
		from alembic.migration import MigrationContext
		from alembic.operations import Operations
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		path = os.path.join(root, "alembic", "versions", "fcbedec89391_forum_solved_columns.py")
		spec = importlib.util.spec_from_file_location("forum_solved_columns", path)
		migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(migration)
		with engine.begin() as conn :
			conn.execute(sa.text("ALTER TABLE forums DROP COLUMN solved_tag_id, DROP COLUMN lock_on_solve"))
			with Operations.context(MigrationContext.configure(conn)) :
				migration.upgrade()
				migration.upgrade()  # a second run changes nothing
			columns = {c["name"] for c in sa.inspect(conn).get_columns("forums")}
		self.assertTrue({"solved_tag_id", "lock_on_solve"} <= columns)
		self.assertFalse(ForumTransactions().get(FORUM).lock_on_solve, "existing forums default to not locking")


if __name__ == "__main__" :
	unittest.main()
