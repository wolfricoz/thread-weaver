"""Tests for tag rules (classes/discordcontrollers/forum/TagRules.py, /forum tagrule, overhaul item 02-5).

Each rule type works on create and edit as decided; staff are skipped by require and forbid.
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

from classes.discordcontrollers.forum import Solved, TagRules  # noqa: E402
from classes.discordcontrollers.forum.TagRules import RuleType  # noqa: E402
from classes.kernel import Modules, Scheduler  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ForumTagRuleTransactions import ForumTagRuleTransactions  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402

GUILD, FORUM, THREAD, OWNER, STAFF = 801, 8010, 80100, 1, 2
BUG, FEATURE, URGENT, HELP, EXTRA, SIXTH = TAGS = [810, 811, 812, 813, 814, 815]
NAMES = dict(zip(TAGS, ["Bug", "Feature", "Urgent", "Help", "Extra", "Sixth"]))


def run(coro) :
	return asyncio.run(coro)


def drain() :
	async def go() :
		while not Queue().empty() :
			await Queue().start()

	run(go())


def tag(tag_id) :
	return SimpleNamespace(id=tag_id, name=NAMES[tag_id])


def member(user_id=OWNER, staff=False) :
	return SimpleNamespace(id=user_id, bot=False, roles=[], mention=f"<@{user_id}>",
	                       guild_permissions=discord.Permissions(manage_messages=staff))


class TagRuleTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		config = ConfigData()
		self.cache = patch.dict(config.data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}})
		self.cache.start()
		self.handlers = dict(Scheduler._handlers)
		Scheduler._queued.clear()
		Queue().clear()
		self.rules = ForumTagRuleTransactions()
		self.forum = MagicMock(spec=discord.ForumChannel, id=FORUM, mention=f"<#{FORUM}>")
		self.forum.available_tags = [tag(t) for t in TAGS]
		self.forum.get_tag = lambda tag_id : next((t for t in self.forum.available_tags if t.id == tag_id), None)
		self.staff_channel = SimpleNamespace(id=999, send=AsyncMock())

	def tearDown(self) :
		Queue().clear()
		Scheduler._handlers.clear()
		Scheduler._handlers.update(self.handlers)
		self.cache.stop()
		drop_bot_database()

	def thread(self, *tags, name="A post", archived=False) :
		thread = MagicMock(spec=discord.Thread, id=THREAD, parent_id=FORUM, archived=archived,
		                   jump_url="https://discord.com/x")
		thread.name, thread.parent = name, self.forum
		thread.guild = SimpleNamespace(id=GUILD, get_channel=lambda i : self.staff_channel if i == 999 else None)
		thread.applied_tags = [tag(t) for t in tags]
		thread.send, thread.edit, thread.add_tags = AsyncMock(), AsyncMock(), AsyncMock()
		return thread

	def message(self, author=None, content="") :
		return SimpleNamespace(id=THREAD, author=author or member(), content=content)

	def timers(self) :
		return Scheduler.pending(GUILD, TagRules.FIX_KIND)


class TestRequireAndForbid(TagRuleTestCase) :

	def test_broken_rules_get_one_reply_and_a_timer(self) :
		self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=3)
		self.rules.add(FORUM, RuleType.FORBID, [BUG, FEATURE])
		thread = self.thread(BUG, FEATURE)
		run(TagRules.on_new_post(thread, self.message()))
		text = thread.send.call_args.args[0]
		self.assertIn("<@1>", text)
		self.assertIn("at least 3 tags (it has 2)", text)
		self.assertIn("**Bug** and **Feature** can't be used together", text)
		[timer] = self.timers()
		self.assertAlmostEqual((timer.run_at - datetime.now(timezone.utc)).total_seconds(), 600, delta=30)
		run(TagRules.on_first_message_edit(thread, self.message()))
		self.assertEqual(thread.send.await_count, 1, "an edit while the timer runs doesn't repeat the reply")
		self.assertEqual(len(self.timers()), 1)

	def test_checked_on_edit(self) :
		self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=1)
		run(TagRules.on_first_message_edit(self.thread(), self.message()))
		self.assertEqual(len(self.timers()), 1)

	def test_staff_and_solved_posts_are_skipped(self) :
		self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=1)
		thread = self.thread()
		run(TagRules.on_new_post(thread, self.message(member(STAFF, staff=True))))
		run(TagRules.on_first_message_edit(thread, self.message(member(STAFF, staff=True))))
		ForumThreadTransactions().update(THREAD, solved_at=datetime.now(timezone.utc))
		run(TagRules.on_first_message_edit(thread, self.message()))
		thread.send.assert_not_awaited()
		self.assertEqual(self.timers(), [])

	def test_fine_or_part_of_a_combination(self) :
		self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=1)
		self.rules.add(FORUM, RuleType.FORBID, [BUG, FEATURE, HELP])
		run(TagRules.on_new_post(self.thread(BUG, FEATURE), self.message()))
		self.assertEqual(self.timers(), [])

	def test_rule_with_a_deleted_tag_cant_be_broken(self) :
		self.rules.add(FORUM, RuleType.FORBID, [BUG, FEATURE])
		self.forum.available_tags = [tag(BUG)]
		[rule] = self.rules.for_forum(FORUM)
		self.assertEqual(TagRules.problems([rule], {BUG, FEATURE}, self.forum), [])
		self.assertIn("deleted tag", TagRules.describe(rule, self.forum))


class TestTimer(TagRuleTestCase) :

	def run_timer(self, thread) :
		bot = SimpleNamespace(get_channel=lambda i : thread)
		Scheduler.register(TagRules.FIX_KIND, lambda action : TagRules.close_unfixed(bot, action))
		Scheduler.run_due(datetime.now(timezone.utc) + timedelta(minutes=11))
		drain()

	def setUp(self) :
		super().setUp()
		self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=1)
		run(TagRules.on_new_post(self.thread(), self.message()))

	def test_closes_when_not_fixed(self) :
		thread = self.thread()
		self.run_timer(thread)
		self.assertEqual(thread.edit.call_args.kwargs["archived"], True)
		self.assertNotIn("locked", thread.edit.call_args.kwargs)
		thread.delete.assert_not_called()

	def test_left_alone_when_fixed_closed_or_module_off(self) :
		fixed, closed = self.thread(BUG), self.thread(archived=True)
		self.run_timer(fixed)
		fixed.edit.assert_not_awaited()
		action = Scheduler.Action(1, GUILD, TagRules.FIX_KIND, THREAD, datetime.now(timezone.utc))
		run(TagRules.close_unfixed(SimpleNamespace(get_channel=lambda i : closed), action))
		closed.edit.assert_not_awaited()
		off = self.thread()
		with patch.object(Modules, "is_enabled", return_value=False) :
			run(TagRules.close_unfixed(SimpleNamespace(get_channel=lambda i : off), action))
		off.edit.assert_not_awaited()

	def test_fixing_the_tags_stops_the_timer(self) :
		run(TagRules.on_tags_changed(self.thread(), set()))
		self.assertEqual(len(self.timers()), 1, "still broken")
		thread = self.thread(BUG)
		run(TagRules.on_tags_changed(thread, {BUG}))
		self.assertEqual(self.timers(), [])
		self.assertIn("stays open", thread.send.call_args.args[0])

	def test_missing_permission(self) :
		thread = self.thread()
		thread.edit.side_effect = discord.Forbidden(MagicMock(status=403), "Missing Permissions")
		with patch.object(Solved.PermissionNotice, "notify", new=AsyncMock()) as notify :
			self.run_timer(thread)
		self.assertEqual(notify.call_args.kwargs["missing"], ["manage_threads"])


class TestAutotag(TagRuleTestCase) :

	def added(self, thread) :
		return [t.id for t in thread.add_tags.call_args.args] if thread.add_tags.await_count else []

	def test_title_or_first_message(self) :
		self.rules.add(FORUM, RuleType.AUTOTAG, [BUG], pattern="crash|error")
		self.rules.add(FORUM, RuleType.AUTOTAG, [FEATURE], pattern="please add")
		thread = self.thread(name="It CRASHES")
		run(TagRules.on_new_post(thread, self.message(content="Could you Please Add a fix")))
		self.assertEqual(self.added(thread), [BUG, FEATURE])

	def test_counts_for_require(self) :
		self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=1)
		self.rules.add(FORUM, RuleType.AUTOTAG, [BUG], pattern="crash")
		run(TagRules.on_new_post(self.thread(name="crash"), self.message()))
		self.assertEqual(self.timers(), [])

	def test_five_tag_limit_and_no_repeats(self) :
		for t in (BUG, EXTRA, SIXTH) :
			self.rules.add(FORUM, RuleType.AUTOTAG, [t], pattern="crash")
		thread = self.thread(BUG, FEATURE, URGENT, HELP, name="crash")
		run(TagRules.on_new_post(thread, self.message()))
		self.assertEqual(self.added(thread), [EXTRA])

	def test_not_on_edits(self) :
		self.rules.add(FORUM, RuleType.AUTOTAG, [BUG], pattern="crash")
		thread = self.thread(name="crash")
		run(TagRules.on_first_message_edit(thread, self.message()))
		thread.add_tags.assert_not_awaited()

	def test_broken_stored_pattern_is_skipped(self) :
		self.rules.add(FORUM, RuleType.AUTOTAG, [BUG], pattern="(?=x)")
		self.rules.add(FORUM, RuleType.AUTOTAG, [HELP], pattern="crash")
		thread = self.thread(name="crash")
		with self.assertLogs(level="WARNING") :
			run(TagRules.on_new_post(thread, self.message()))
		self.assertEqual(self.added(thread), [HELP])


class TestAlert(TagRuleTestCase) :

	def test_channel_alert_with_cooldown(self) :
		self.rules.add(FORUM, RuleType.ALERT, [URGENT], alert_role=55, alert_channel=999, cooldown=10)
		[rule] = self.rules.for_forum(FORUM)
		run(TagRules.on_new_post(self.thread(URGENT, name="@everyone help"), self.message()))
		run(TagRules.on_new_post(self.thread(URGENT), self.message()))
		drain()
		self.assertEqual(self.staff_channel.send.await_count, 1)
		text = self.staff_channel.send.call_args.args[0]
		self.assertIn("<@&55>", text)
		self.assertIn("https://discord.com/x", text)
		self.assertNotIn("@everyone", text, "a post title can't ping through the bot")
		later = datetime.now(timezone.utc) + timedelta(minutes=11)
		self.assertTrue(self.rules.claim_alert(rule.id, later, timedelta(minutes=10)))

	def test_role_only_pings_in_the_post(self) :
		self.rules.add(FORUM, RuleType.ALERT, [URGENT], alert_role=55, cooldown=10)
		thread = self.thread(BUG)
		run(TagRules.on_new_post(thread, self.message()))
		drain()
		thread.send.assert_not_awaited()
		run(TagRules.on_tags_changed(thread, {URGENT}))
		drain()
		self.assertIn("<@&55>", thread.send.call_args.args[0])


class TestListeners(TagRuleTestCase) :

	def test_edit_of_the_first_message_only(self) :
		from classes.automod.Engine import Verdict
		from listeners.ThreadAutoMod import ThreadAutoMod
		cog = ThreadAutoMod(MagicMock())
		self.assertIn(TagRules.FIX_KIND, Scheduler._handlers)
		for message_id, result, expected in ((THREAD, True, 1), (THREAD, None, 1), (THREAD, False, 0), (5, True, 0)) :
			with self.subTest(message_id=message_id, result=result), patch("listeners.ThreadAutoMod.AutoMod"), \
					patch("listeners.ThreadAutoMod.Engine.check", new=AsyncMock(return_value=Verdict(result is False, forum=result))), \
					patch("listeners.ThreadAutoMod.Queue"), \
					patch.object(TagRules, "on_first_message_edit", new=MagicMock()) as check :
				thread = self.thread()
				after = SimpleNamespace(id=message_id, channel=thread, guild=thread.guild)
				run(cog.on_message_edit(None, after))
				self.assertEqual(check.call_count, expected)

	def test_tag_changes_reach_the_rules(self) :
		from listeners.ForumThreads import ForumThreads
		before, after = self.thread(BUG), self.thread(BUG, URGENT)
		before.locked = after.locked = False
		with patch.object(TagRules, "on_tags_changed", new=MagicMock()) as changed, patch("listeners.ForumThreads.Queue") :
			run(ForumThreads(MagicMock()).on_thread_update(before, after))
			changed.assert_called_once_with(after, {URGENT})
			changed.reset_mock()
			run(ForumThreads(MagicMock()).on_thread_update(after, before))
			changed.assert_called_once_with(before, set())
			changed.reset_mock()
			run(ForumThreads(MagicMock()).on_thread_update(after, after))
			changed.assert_not_called()


class TestCommands(TagRuleTestCase) :

	def setUp(self) :
		super().setUp()
		from modules.Forums import Forums
		self.cog = Forums(MagicMock())

	def call(self, name, *args, **kwargs) :
		inter = MagicMock()
		inter.response.send_message = AsyncMock()
		inter.followup.send = AsyncMock()
		run(getattr(type(self.cog), name).callback(self.cog, inter, self.forum, *args, **kwargs))
		return inter.response.send_message.call_args.args[0], inter

	def test_require_replaces(self) :
		self.call("tagrule_require", 1)
		self.call("tagrule_require", 2)
		self.assertEqual([r.minimum for r in self.rules.for_forum(FORUM)], [2])

	def test_forbid_needs_different_tags(self) :
		for bad in ((str(BUG), str(BUG)), ("Bug", "nope")) :
			self.assertIn("different tags", self.call("tagrule_forbid", *bad)[0])
		self.call("tagrule_forbid", str(BUG), "feature")
		self.assertEqual([r.tags for r in self.rules.for_forum(FORUM)], [f"{BUG},{FEATURE}"])

	def test_autotag_validates_the_pattern(self) :
		self.assertIn("characters", self.call("tagrule_autotag", "Bug", "x")[0])
		self.assertIn("isn't valid", self.call("tagrule_autotag", "Bug", "(?=crash)")[0])
		self.assertIn("no such tag", self.call("tagrule_autotag", "Nope", "crash")[0])
		self.assertEqual(self.rules.for_forum(FORUM), [])
		self.call("tagrule_autotag", "Bug", "crash|error")
		self.assertEqual(self.rules.for_forum(FORUM)[0].pattern, "crash|error")

	def test_alert_needs_a_target(self) :
		self.assertIn("Pick a role", self.call("tagrule_alert", "Urgent")[0])
		self.call("tagrule_alert", "Urgent", role=SimpleNamespace(id=55, mention="@Staff"), cooldown=5)
		[rule] = self.rules.for_forum(FORUM)
		self.assertEqual((rule.alert_role, rule.alert_channel, rule.cooldown), (55, None, 5))

	def test_forum_must_be_set_up(self) :
		self.forum.id = 1
		self.assertIn("/forum add", self.call("tagrule_require", 1)[0])

	def test_remove_only_from_its_own_forum(self) :
		rule_id = self.rules.add(FORUM, RuleType.REQUIRE, [], minimum=1)
		self.assertFalse(self.rules.delete(1, rule_id))
		self.assertIn("Removed", self.call("tagrule_remove", rule_id)[0])
		self.assertIn("has no rule", self.call("tagrule_remove", rule_id)[0])

	def test_long_list_stays_private(self) :
		for _ in range(30) :
			self.rules.add(FORUM, RuleType.AUTOTAG, [BUG], pattern="x" * 90)
		first, inter = self.call("tagrule_list")
		pages = [first] + [c.args[0] for c in inter.followup.send.call_args_list]
		self.assertGreater(len(pages), 1)
		self.assertTrue(all(len(p) <= 2000 for p in pages))
		self.assertEqual("\n".join(pages).count("x" * 90), 30)
		self.assertTrue(all(c.kwargs["ephemeral"] for c in inter.followup.send.call_args_list))

	def test_commands_need_manage_server_and_the_module(self) :
		group = next(c for c in type(self.cog).__cog_app_commands_group__.commands if c.name == "tagrule") \
			if getattr(type(self.cog), "__cog_app_commands_group__", None) else self.cog.tagrule
		self.assertEqual({c.name for c in group.commands}, {"require", "forbid", "autotag", "alert", "remove", "list"})
		for command in self.cog.tagrule.commands :
			self.assertTrue(command.checks, f"{command.name} has no permission check")
			self.assertIs(command.binding, self.cog, "so the cog's module check applies")


if __name__ == "__main__" :
	unittest.main()
