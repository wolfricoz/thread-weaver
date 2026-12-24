"""Tests for post templates (classes/discordcontrollers/forum/Templates.py, /forum template, overhaul item 02-6).

Filling in pins the answers; unfilled posts get the reminder and then close; staff are exempt.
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

from classes.discordcontrollers.forum import PostControls, Solved, Templates  # noqa: E402
from classes.kernel import Modules, Scheduler  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ForumTemplateTransactions import ForumTemplateTransactions  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from views.forum import PostCompanion  # noqa: E402
from views.forum.TemplateModal import TemplateModal  # noqa: E402

GUILD, FORUM, THREAD, OWNER, STAFF = 901, 9010, 90100, 1, 2
LONG = "Which version of the bot are you running, and since when does the problem happen?"


def run(coro) :
	return asyncio.run(coro)


def member(user_id=OWNER, staff=False) :
	return SimpleNamespace(id=user_id, bot=False, roles=[], mention=f"<@{user_id}>",
	                       guild_permissions=discord.Permissions(manage_messages=staff))


class TemplateTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		self.questions = ForumTemplateTransactions()
		config = ConfigData()
		self.cache = patch.dict(config.data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}})
		self.cache.start()
		self.handlers = dict(Scheduler._handlers)
		Scheduler._queued.clear()
		Queue().clear()

	def tearDown(self) :
		Queue().clear()
		Scheduler._handlers.clear()
		Scheduler._handlers.update(self.handlers)
		self.cache.stop()
		drop_bot_database()

	def form(self) :
		self.questions.add(FORUM, "Version?", True)
		self.questions.add(FORUM, LONG, False)

	def thread(self, archived=False) :
		thread = MagicMock(spec=discord.Thread, id=THREAD, parent_id=FORUM, archived=archived, locked=False)
		thread.parent = MagicMock(spec=discord.ForumChannel, id=FORUM)
		thread.guild = SimpleNamespace(id=GUILD, get_thread=lambda i : thread)
		thread.message = MagicMock(id=777, pin=AsyncMock())
		thread.send = AsyncMock(return_value=thread.message)
		thread.edit = AsyncMock()
		return thread

	def interaction(self, thread, user=None) :
		inter = MagicMock(user=user or member(), channel=thread)
		for name in ("send_message", "send_modal", "defer") :
			setattr(inter.response, name, AsyncMock())
		inter.followup.send = AsyncMock()
		return inter

	def post(self) :
		return ForumThreadTransactions().get(THREAD)

	def timers(self) :
		return {a.kind : a.run_at for a in Scheduler.pending(GUILD)}


class TestBegin(TemplateTestCase) :

	def test_starts_the_timers(self) :
		self.form()
		self.assertTrue(Templates.begin(self.thread(), member()))
		self.assertIs(self.post().form_filled, False)
		now, timers = datetime.now(timezone.utc), self.timers()
		self.assertAlmostEqual((timers[Templates.REMIND_KIND] - now).total_seconds(), 600, delta=30)
		self.assertAlmostEqual((timers[Templates.CLOSE_KIND] - now).total_seconds(), 1800, delta=30)
		self.assertFalse(Templates.begin(self.thread(), member()), "only once per post")
		self.assertEqual(len(Scheduler.pending(GUILD)), 2)

	def test_staff_and_forums_without_a_form(self) :
		self.assertFalse(Templates.begin(self.thread(), member()))
		self.form()
		self.assertFalse(Templates.begin(self.thread(), member(STAFF, staff=True)))
		self.assertEqual(self.timers(), {})

	def test_companion_shows_the_form_until_filled(self) :
		self.form()
		Templates.begin(self.thread(), member())
		context = PostCompanion.CompanionContext(self.thread(), self.post())
		self.assertIn("Fill in the form", run(Templates.section(context)))
		self.assertTrue(PostCompanion._buttons["form"].show(context))
		ForumThreadTransactions().update(THREAD, form_filled=True)
		context = PostCompanion.CompanionContext(self.thread(), self.post())
		self.assertIsNone(run(Templates.section(context)))
		self.assertFalse(PostCompanion._buttons["form"].show(context))


class TestFilling(TemplateTestCase) :

	def setUp(self) :
		super().setUp()
		self.form()
		self.t = self.thread()
		Templates.begin(self.t, member())

	def open(self, user=None) :
		inter = self.interaction(self.t, user)
		run(Templates.open_form(inter, self.post()))
		return inter

	def test_only_the_owner(self) :
		inter = self.open(member(STAFF, staff=True))
		inter.response.send_modal.assert_not_awaited()
		self.assertIn("Only the post's owner", inter.response.send_message.call_args.args[0])

	def test_form_fits_discords_limits(self) :
		modal = self.open().response.send_modal.call_args.args[0]
		self.assertIsInstance(modal, TemplateModal)
		labels = [item for item in modal.children]
		self.assertEqual([(l.text, l.description) for l in labels], [("Version?", None), ("Question 2", LONG)])
		self.assertEqual([f.required for f in modal.fields], [True, False])
		worst = Templates.MAX_QUESTIONS * (Templates.MAX_QUESTION + modal.fields[0].max_length)
		self.assertLess(worst + 100, 6000, "a full form fits in one embed")

	def test_answers_are_posted_and_pinned(self) :
		modal = self.open().response.send_modal.call_args.args[0]
		modal.fields[0]._value, modal.fields[1]._value = " 1.2 ", ""
		inter = self.interaction(self.t)
		run(modal.on_submit(inter))
		embed = self.t.send.call_args_list[0].kwargs["embed"]
		self.assertEqual([(f.name, f.value) for f in embed.fields], [("Version?", "1.2"), (LONG, "*No answer*")])
		self.t.message.pin.assert_awaited_once()
		self.assertIs(self.post().form_filled, True)
		self.assertEqual(self.timers(), {}, "no reminder or close any more")
		self.assertTrue(inter.followup.send.call_args.kwargs["ephemeral"])
		again = self.interaction(self.t)
		run(modal.on_submit(again))
		self.assertIn("already", again.followup.send.call_args.args[0])

	def test_cant_pin(self) :
		self.t.message.pin.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
		inter = self.interaction(self.t)
		with patch.object(Solved.PermissionNotice, "notify", new=AsyncMock()) as notify :
			run(Templates.submit(inter, ["Version?"], ["1"]))
		self.assertEqual(notify.call_args.kwargs["missing"], ["pin_messages"])
		self.assertIs(self.post().form_filled, True, "the form still counts as filled in")
		self.assertIn("couldn't pin", inter.followup.send.call_args.args[0])

	def test_form_removed_meanwhile(self) :
		self.questions.remove(FORUM, 1)
		self.questions.remove(FORUM, 1)
		inter = self.open()
		inter.response.send_modal.assert_not_awaited()
		self.assertIsNone(self.post().form_filled)
		self.assertEqual(self.timers(), {})


class TestTimers(TemplateTestCase) :

	def setUp(self) :
		super().setUp()
		self.form()
		self.t = self.thread()
		Templates.begin(self.t, member())
		Templates.register(SimpleNamespace(get_channel=lambda i : self.t))

	def after(self, minutes) :
		Scheduler.run_due(datetime.now(timezone.utc) + timedelta(minutes=minutes))

		async def go() :
			while not Queue().empty() :
				await Queue().start()

		run(go())

	def test_reminder_then_close(self) :
		self.after(9)
		self.t.send.assert_not_awaited()
		self.after(11)
		self.assertIn("<@1>", self.t.send.call_args.args[0])
		self.t.edit.assert_not_awaited()
		self.after(31)
		self.assertEqual(self.t.send.await_count, 2)
		self.assertTrue(self.t.edit.call_args.kwargs["archived"])

	def test_nothing_to_do(self) :
		cases = {"filled" : dict(form_filled=True), "solved" : dict(solved_at=datetime.now(timezone.utc))}
		action = Scheduler.Action(1, GUILD, Templates.CLOSE_KIND, THREAD, datetime.now(timezone.utc))
		bot = SimpleNamespace(get_channel=lambda i : self.t)
		for name, change in cases.items() :
			with self.subTest(name) :
				ForumThreadTransactions().update(THREAD, form_filled=False, solved_at=None)
				ForumThreadTransactions().update(THREAD, **change)
				run(Templates.close_unfilled(bot, action))
		ForumThreadTransactions().update(THREAD, form_filled=False, solved_at=None)
		self.t.archived = True
		run(Templates.close_unfilled(bot, action))
		self.t.archived = False
		with patch.object(Modules, "is_enabled", return_value=False) :
			run(Templates.close_unfilled(bot, action))
		self.t.send.assert_not_awaited()
		self.t.edit.assert_not_awaited()

	def test_owner_reopens_by_filling_in(self) :
		self.t.archived = True
		refused = run(PostControls.reopen(self.t, self.post(), member()))
		self.assertFalse(refused.ok)
		self.assertIn("Fill in the form", refused.message)
		self.assertTrue(run(PostControls.reopen(self.t, self.post(), member(STAFF, staff=True))).ok)


class TestCommands(TemplateTestCase) :

	def call(self, name, *args) :
		from modules.Forums import Forums
		inter = self.interaction(None)
		run(getattr(Forums, name).callback(Forums(MagicMock()), inter, SimpleNamespace(id=FORUM, mention="#help"), *args))
		return inter.response.send_message.call_args.args[0]

	def test_add_up_to_five_remove_renumbers(self) :
		self.assertIn("no form", self.call("template_list"))
		for n in range(1, 6) :
			self.assertIn(f"question {n}", self.call("template_add", f"Q{n}?", n != 5))
		self.assertIn("at most", self.call("template_add", "Q6?", True))
		self.assertIn("Removed", self.call("template_remove", 2))
		self.assertIn("no question 5", self.call("template_remove", 5))
		listed = self.call("template_list")
		self.assertIn("2. Q3?", listed)
		self.assertIn("4. Q5? (optional)", listed)

	def test_every_command_needs_manage_server(self) :
		from modules.Forums import Forums
		commands = Forums(MagicMock()).template.commands
		self.assertEqual({c.name for c in commands}, {"add", "remove", "list"})
		self.assertTrue(all(c.checks for c in commands))


if __name__ == "__main__" :
	unittest.main()
