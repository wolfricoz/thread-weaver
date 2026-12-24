"""Tests for OP self-service (classes/discordcontrollers/forum/PostControls.py, modules/Posts.py, item 02-4).

The OP (or the new owner) can do each action; nobody else can; staff locks hold.
Runs against the test database; Discord is stubbed.
"""
import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import PostControls, Solved  # noqa: E402
from classes.kernel import Modules, Scheduler  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from views.forum import PostCompanion  # noqa: E402

GUILD, FORUM, THREAD = 701, 7010, 70100
OWNER, STAFF, OTHER, NEW_OWNER = 1, 2, 3, 4


def run(coro) :
	return asyncio.run(coro)


def member(user_id, staff=False, bot=False) :
	return SimpleNamespace(id=user_id, bot=bot, guild=SimpleNamespace(id=GUILD), roles=[],
	                       guild_permissions=discord.Permissions(manage_messages=staff), mention=f"<@{user_id}>")


def make_thread(archived=False, locked=False) :
	thread = MagicMock(spec=discord.Thread)
	thread.id = THREAD
	thread.name = "Old title"
	# As in discord.py, an archived thread isn't in the guild's cache.
	thread.guild = SimpleNamespace(id=GUILD, get_thread=lambda i : None if thread.archived else thread)
	thread.parent = MagicMock(spec=discord.ForumChannel, id=FORUM, available_tags=[], get_tag=lambda i : None)
	thread.applied_tags = []
	thread.archived = archived
	thread.locked = locked
	thread.send = AsyncMock(return_value=MagicMock(id=999))
	thread.edit = AsyncMock()
	thread.remove_tags = AsyncMock()
	return thread


class ControlsTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		config = ConfigData()
		self.cache = patch.dict(config.data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}})
		self.cache.start()
		self.refresh = patch.object(PostCompanion, "refresh", new=AsyncMock())
		self.refresh.start()
		self.notice = patch.object(Solved.PermissionNotice, "notify", new=AsyncMock())
		self.notice.start()
		PostControls.bot_locks.clear()
		PostControls._renames.clear()

	def tearDown(self) :
		PostControls.bot_locks.clear()
		PostControls._renames.clear()
		self.notice.stop()
		self.refresh.stop()
		self.cache.stop()
		drop_bot_database()

	def post(self) :
		return ForumThreadTransactions().get(THREAD)


class TestWhoCan(ControlsTestCase) :

	def test_owner_and_staff_only(self) :
		for action in ("rename", "close", "reopen", "handover") :
			with self.subTest(action=action) :
				thread = make_thread(archived=action == "reopen")
				calls = {"rename" : lambda by : PostControls.rename(thread, self.post(), by, "New"),
				         "close" : lambda by : PostControls.close(thread, self.post(), by),
				         "reopen" : lambda by : PostControls.reopen(thread, self.post(), by),
				         "handover" : lambda by : PostControls.handover(thread, self.post(), by, member(NEW_OWNER))}
				refused = run(calls[action](member(OTHER)))
				self.assertFalse(refused.ok)
				self.assertIn("Only the post's owner and staff", refused.message)
				thread.edit.assert_not_awaited()
				self.assertTrue(run(calls[action](member(OWNER))).ok, action)
				ForumThreadTransactions().update(THREAD, owner_id=OWNER)

	def test_new_owner_takes_over(self) :
		run(PostControls.handover(make_thread(), self.post(), member(OWNER), member(NEW_OWNER)))
		self.assertEqual(self.post().owner_id, NEW_OWNER)
		self.assertTrue(run(PostControls.rename(make_thread(), self.post(), member(NEW_OWNER), "Mine now")).ok)
		self.assertFalse(run(PostControls.rename(make_thread(), self.post(), member(OWNER), "Not mine")).ok)


class TestActions(ControlsTestCase) :

	def test_rename(self) :
		thread = make_thread()
		result = run(PostControls.rename(thread, self.post(), member(OWNER), "  Bot   crashes  "))
		self.assertTrue(result.ok)
		self.assertEqual(thread.edit.call_args.kwargs["name"], "Bot crashes")
		self.assertFalse(run(PostControls.rename(thread, self.post(), member(OWNER), "x" * 101)).ok)

	def test_rename_rate_limited(self) :
		thread = make_thread()
		thread.edit.side_effect = discord.HTTPException(MagicMock(status=429), "You are being rate limited.")
		result = run(PostControls.rename(thread, self.post(), member(OWNER), "New"))
		self.assertFalse(result.ok)
		self.assertIn("Discord refused", result.message)

	def test_third_rename_in_ten_minutes_is_refused(self) :
		thread = make_thread()
		with patch.object(PostControls, "time", SimpleNamespace(monotonic=MagicMock(side_effect=[1000, 1100, 1200, 1601]))) :
			results = [run(PostControls.rename(thread, self.post(), member(OWNER), f"Title {n}")).ok for n in range(4)]
		self.assertEqual(results, [True, True, False, True])
		self.assertEqual(thread.edit.await_count, 3)

	def test_close_and_reopen(self) :
		thread = make_thread()
		self.assertTrue(run(PostControls.close(thread, self.post(), member(OWNER))).ok)
		self.assertTrue(thread.edit.call_args.kwargs["archived"])
		thread.archived = True
		self.assertFalse(run(PostControls.close(thread, self.post(), member(OWNER))).ok, "already closed")
		self.assertTrue(run(PostControls.reopen(thread, self.post(), member(OWNER))).ok)
		self.assertEqual(thread.edit.call_args.kwargs["archived"], False)

	def test_reopen_a_solved_post_undoes_solved(self) :
		thread = make_thread()
		run(Solved.solve(thread, self.post(), member(OWNER), []))
		result = run(PostControls.reopen(thread, self.post(), member(OWNER)))
		self.assertTrue(result.ok)
		self.assertIsNone(self.post().solved_at)
		self.assertEqual(Scheduler.pending(GUILD, Solved.CLOSE_KIND), [])

	def test_handover_rules(self) :
		self.assertFalse(run(PostControls.handover(make_thread(), self.post(), member(OWNER), member(9, bot=True))).ok)
		self.assertFalse(run(PostControls.handover(make_thread(), self.post(), member(OWNER), member(OWNER))).ok)
		thread = make_thread()
		self.assertTrue(run(PostControls.handover(thread, self.post(), member(STAFF, staff=True), member(NEW_OWNER))).ok)
		self.assertIn("handed this post over to <@4>", thread.send.call_args.args[0])
		PostCompanion.refresh.assert_awaited_with(thread)


class TestLocks(ControlsTestCase) :

	def test_only_staff_lock(self) :
		self.assertFalse(run(PostControls.lock(make_thread(), self.post(), member(OWNER), True)).ok)
		thread = make_thread()
		self.assertTrue(run(PostControls.lock(thread, self.post(), member(STAFF, staff=True), True)).ok)
		self.assertTrue(self.post().staff_locked)
		self.assertTrue(thread.edit.call_args.kwargs["locked"])

	def test_owner_cant_reopen_a_staff_locked_post(self) :
		ForumThreadTransactions().update(THREAD, staff_locked=True)
		thread = make_thread(archived=True, locked=True)
		result = run(PostControls.reopen(thread, self.post(), member(OWNER)))
		self.assertFalse(result.ok)
		self.assertIn("only staff", result.message)
		thread.edit.assert_not_awaited()
		self.assertTrue(run(PostControls.reopen(thread, self.post(), member(STAFF, staff=True))).ok)
		self.assertFalse(self.post().staff_locked)
		self.assertEqual(thread.edit.call_args.kwargs["locked"], False)

	def test_lock_set_by_hand_counts_as_staff(self) :
		from listeners.ForumThreads import ForumThreads
		listener = ForumThreads(MagicMock())
		run(listener.on_thread_update(SimpleNamespace(locked=False, applied_tags=[]), SimpleNamespace(id=THREAD, locked=True, applied_tags=[])))
		self.assertTrue(self.post().staff_locked)
		run(listener.on_thread_update(SimpleNamespace(locked=True, applied_tags=[]), SimpleNamespace(id=THREAD, locked=False, applied_tags=[])))
		self.assertFalse(self.post().staff_locked)

	def test_bots_own_lock_is_not_a_staff_lock(self) :
		from listeners.ForumThreads import ForumThreads
		ForumTransactions().set_settings(FORUM, lock_on_solve=True)
		ForumThreadTransactions().update(THREAD, solved_at=datetime.now(timezone.utc))
		thread = make_thread()
		bot = SimpleNamespace(get_channel=lambda channel_id : thread)
		run(Solved.close_after_grace(bot, Scheduler.Action(1, GUILD, Solved.CLOSE_KIND, THREAD, datetime.now(timezone.utc))))
		run(ForumThreads(MagicMock()).on_thread_update(SimpleNamespace(locked=False, applied_tags=[]), SimpleNamespace(id=THREAD, locked=True, applied_tags=[])))
		self.assertFalse(self.post().staff_locked)
		self.assertEqual(PostControls.bot_locks, set())


	def test_uncached_post_leaves_no_mark(self) :
		"""discord.py reports no update for an uncached thread; a leftover mark would hide the next staff lock."""
		from listeners.ForumThreads import ForumThreads
		ForumThreadTransactions().update(THREAD, staff_locked=True)
		run(PostControls.reopen(make_thread(archived=True, locked=True), self.post(), member(STAFF, staff=True)))
		self.assertEqual(PostControls.bot_locks, set())
		run(ForumThreads(MagicMock()).on_thread_update(SimpleNamespace(locked=False, applied_tags=[]), SimpleNamespace(id=THREAD, locked=True, applied_tags=[])))
		self.assertTrue(self.post().staff_locked)

	def test_refused_lock_leaves_no_mark(self) :
		thread = make_thread()
		thread.edit.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
		self.assertFalse(run(PostControls.lock(thread, self.post(), member(STAFF, staff=True), True)).ok)
		self.assertEqual(PostControls.bot_locks, set())
		self.assertFalse(self.post().staff_locked)


class TestCommandsAndButtons(ControlsTestCase) :

	def setUp(self) :
		super().setUp()
		from modules.Posts import PostCommands
		self.saved = dict(PostCompanion._buttons)
		self.cog = PostCommands(MagicMock())

	def tearDown(self) :
		PostCompanion._buttons.clear()
		PostCompanion._buttons.update(self.saved)
		super().tearDown()

	def interaction(self, user, channel_id=THREAD) :
		inter = MagicMock()
		inter.user = user
		inter.channel = make_thread()
		inter.channel_id = channel_id
		inter.response.send_message = AsyncMock()
		inter.response.send_modal = AsyncMock()
		inter.response.defer = AsyncMock()
		inter.followup.send = AsyncMock()
		inter.edit_original_response = AsyncMock()
		return inter

	def test_commands_defer_then_reply_privately(self) :
		inter = self.interaction(member(OWNER))
		run(self.cog.rename.callback(self.cog, inter, "New"))
		inter.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
		self.assertIn("Renamed to **New**", inter.followup.send.call_args.args[0])
		self.assertTrue(inter.followup.send.call_args.kwargs["ephemeral"])

	def test_forms_defer_too(self) :
		from views.forum.PostControlViews import HandoverSelect, RenameModal

		async def rename_form() :
			modal = RenameModal(make_thread())
			modal.new_title._value = "From the form"
			inter = self.interaction(member(OWNER))
			await modal.on_submit(inter)
			return inter

		async def handover_form() :
			view = HandoverSelect(make_thread(), member(OWNER))
			inter = self.interaction(member(OWNER))
			view.pick._values = [member(NEW_OWNER)]
			with patch.object(type(view.pick), "values", new=[member(NEW_OWNER)]) :
				await view.pick.callback(inter)
			return inter

		self.assertIn("From the form", run(rename_form()).followup.send.call_args.args[0])
		inter = run(handover_form())
		inter.response.defer.assert_awaited_once()
		self.assertIn("Handed over", inter.edit_original_response.call_args.kwargs["content"])
		self.assertEqual(self.post().owner_id, NEW_OWNER)

	def test_buttons(self) :
		context = PostCompanion.CompanionContext(make_thread(), self.post())
		shown = [b.action for b in sorted(PostCompanion._buttons.values(), key=lambda b : b.order)
		         if b.show is None or b.show(context)]
		self.assertEqual([a for a in shown if a in ("close", "rename", "handover")], ["close", "rename", "handover"])

	def test_rename_button_opens_the_form_for_the_owner_only(self) :
		from views.forum.PostControlViews import RenameModal
		inter = self.interaction(member(OWNER))
		run(self.cog.rename_button(inter, self.post()))
		self.assertIsInstance(inter.response.send_modal.call_args.args[0], RenameModal)
		inter = self.interaction(member(OTHER))
		run(self.cog.rename_button(inter, self.post()))
		inter.response.send_modal.assert_not_awaited()

	def test_handover_picker(self) :
		from views.forum.PostControlViews import HandoverSelect
		inter = self.interaction(member(OWNER))
		run(self.cog.handover_button(inter, self.post()))
		view = inter.response.send_message.call_args.kwargs["view"]
		self.assertIsInstance(view, HandoverSelect)

	def test_command_outside_a_post(self) :
		inter = self.interaction(member(OWNER), channel_id=5)
		run(self.cog.close.callback(self.cog, inter))
		self.assertIn("inside a forum post", inter.response.send_message.call_args.args[0])

	def test_class_docstring_fits_discord(self) :
		from modules.Posts import PostCommands
		self.assertLessEqual(len(PostCommands.__doc__), 100)


if __name__ == "__main__" :
	unittest.main()
