"""Baseline tests for the forum automod checks (classes/discordcontrollers/forum/AutoMod.py).

They pin today's behaviour before sections 02 and 03 move these checks into the Automod rule engine, so the
refactor shows exactly what it changes. The database and Discord objects are stubbed out.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.discordcontrollers.forum import AutoMod as automod_module
from classes.discordcontrollers.forum.AutoMod import AutoMod, AutoModActions
from data.enums.PatternTypes import ForumPatterns

GUILD = 1111
FORUM = 2222
OWNER = 3333


class FakeForumStore :
	"""Stands in for ForumTransactions: one forum's settings and its patterns by type."""

	def __init__(self, minimum_characters=0, duplicates=False) :
		self.forum = SimpleNamespace(minimum_characters=minimum_characters, duplicates=duplicates)
		self.patterns: dict[str, list[str]] = {}

	def get(self, channel_id, current_session=None) :
		return self.forum

	def get_patterns_by_type(self, channel_id, pattern_type) :
		return [SimpleNamespace(pattern=p) for p in self.patterns.get(str(pattern_type), [])]

	def get_all(self, server_id, id_only=False) :
		return [FORUM]


def make_forum(threads=(), archived=()) :
	forum = MagicMock(spec=discord.ForumChannel)
	forum.id = FORUM
	forum.guild = SimpleNamespace(id=GUILD)
	forum.threads = list(threads)

	async def archived_threads(limit=None) :
		for t in archived :
			yield t

	forum.archived_threads = archived_threads
	return forum


def make_thread(thread_id, owner=OWNER, first_message=None, forum=None) :
	thread = MagicMock(spec=discord.Thread)
	thread.id = thread_id
	thread.owner = owner
	thread.parent = forum
	if first_message is None :
		thread.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "gone"))
	else :
		thread.fetch_message = AsyncMock(return_value=first_message)
	return thread


def make_message(content, message_id=10, thread=None, staff=False) :
	perms = SimpleNamespace(administrator=staff, manage_messages=False, manage_guild=False, manage_channels=False)
	return SimpleNamespace(
		id=message_id, content=content, channel=thread, jump_url=f"https://discord.com/channels/{message_id}",
		author=SimpleNamespace(guild_permissions=perms),
	)


class AutoModTestCase(unittest.TestCase) :

	def setUp(self) :
		self.store = FakeForumStore()
		self.patch = patch.object(automod_module, "ForumTransactions", lambda : self.store)
		self.patch.start()
		self.automod = AutoMod()
		self.automod.clear_cache()
		self.forum = make_forum()

	def tearDown(self) :
		self.patch.stop()
		self.automod.clear_cache()


class TestMinimumLength(AutoModTestCase) :

	def test_zero_means_off(self) :
		self.assertEqual(self.automod.check_min_length(make_message(""), self.forum), (None, None))

	def test_short_message_is_flagged(self) :
		self.store.forum.minimum_characters = 10
		action, reason = self.automod.check_min_length(make_message("too short"), self.forum)
		self.assertEqual(action, AutoModActions.SHORT)
		self.assertIn("10 characters", reason)

	def test_exact_length_passes(self) :
		self.store.forum.minimum_characters = 10
		self.assertEqual(self.automod.check_min_length(make_message("x" * 10), self.forum), (None, None))


class TestBlacklist(AutoModTestCase) :

	def test_substring_match_ignores_case(self) :
		self.store.patterns[ForumPatterns.blacklist] = ["Spam"]
		action, reason = self.automod.check_blacklist(make_message("buy SPAMMY things"), self.forum)
		self.assertEqual(action, AutoModActions.BLOCK)
		self.assertIn("`Spam`", reason)

	def test_no_match(self) :
		self.store.patterns[ForumPatterns.blacklist] = ["spam"]
		self.assertEqual(self.automod.check_blacklist(make_message("hello"), self.forum), (None, None))


class TestPatterns(AutoModTestCase) :

	def test_block_pattern(self) :
		self.store.patterns[ForumPatterns.block] = [r"free\s+nitro", r"discord\.gift"]
		action, reason = self.automod.check_patterns("get FREE  Nitro now", self.forum, ForumPatterns.block)
		self.assertEqual(action, AutoModActions.BLOCK)
		self.assertIn("FREE  Nitro", reason)

	def test_warn_pattern(self) :
		self.store.patterns[ForumPatterns.warn] = [r"\bdm me\b"]
		action, reason = self.automod.check_patterns("please DM me", self.forum, ForumPatterns.warn)
		self.assertEqual(action, AutoModActions.WARN)
		self.assertIn("DM me", reason)

	def test_no_patterns(self) :
		self.assertEqual(self.automod.check_patterns("anything", self.forum, ForumPatterns.block), (None, None))

	def test_invalid_pattern_is_ignored(self) :
		self.store.patterns[ForumPatterns.block] = [r"(unclosed"]
		self.assertEqual(self.automod.check_patterns("(unclosed", self.forum, ForumPatterns.block), (None, None))


	def test_a_look_ahead_skips_only_itself(self) :
		"""Saved while patterns were checked with Python's re; it used to stop the forum's whole filter."""
		self.store.patterns[ForumPatterns.block] = [r"((?=x)xyz)", r"(free\s+nitro)"]
		action, _ = self.automod.check_patterns("free nitro", self.forum, ForumPatterns.block)
		self.assertEqual(action, AutoModActions.BLOCK)


class TestRequiredPatterns(AutoModTestCase) :

	def test_all_present(self) :
		self.store.patterns[ForumPatterns.required] = [r"age:\s*\d+", r"looking for"]
		content = "Age: 25, Looking for a group"
		self.assertEqual(self.automod.check_required_patterns(content, self.forum), (None, None))

	def test_first_missing_pattern_is_reported(self) :
		self.store.patterns[ForumPatterns.required] = [r"age:\s*\d+", r"looking for"]
		action, reason = self.automod.check_required_patterns("Age: 25", self.forum)
		self.assertEqual(action, AutoModActions.REQUIRED)
		self.assertIn("looking for", reason)

	def test_a_bad_pattern_is_not_required(self) :
		self.store.patterns[ForumPatterns.required] = [r"((?=x)xyz)", r"looking for"]
		self.assertEqual(self.automod.check_required_patterns("looking for x", self.forum), (None, None))


class TestDuplicates(AutoModTestCase) :

	def run_check(self, message, thread) :
		return asyncio.run(self.automod.check_duplicate(message, thread, self.forum))

	def test_similar_post_by_same_owner_is_flagged(self) :
		earlier = make_message("Looking for a duo partner for ranked games tonight", message_id=50)
		other = make_thread(50, first_message=earlier)
		self.forum.threads = [other]
		thread = make_thread(60)
		action, reason = self.run_check(make_message("Looking for a duo partner for ranked games today", 60), thread)
		self.assertEqual(action, AutoModActions.DUPLICATE)
		self.assertIn(earlier.jump_url, reason)

	def test_archived_posts_are_checked(self) :
		earlier = make_message("Selling my old keyboard, barely used", message_id=50)
		self.forum = make_forum(archived=[make_thread(50, first_message=earlier)])
		action, _ = self.run_check(make_message("Selling my old keyboard, barely used!", 60), make_thread(60))
		self.assertEqual(action, AutoModActions.DUPLICATE)

	def test_other_owners_are_ignored(self) :
		earlier = make_message("Looking for a duo partner for ranked games tonight", message_id=50)
		self.forum.threads = [make_thread(50, owner=9999, first_message=earlier)]
		result = self.run_check(make_message("Looking for a duo partner for ranked games tonight", 60), make_thread(60))
		self.assertEqual(result, (None, None))

	def test_only_the_first_message_is_checked(self) :
		earlier = make_message("same text", message_id=50)
		self.forum.threads = [make_thread(50, first_message=earlier)]
		self.assertEqual(self.run_check(make_message("same text", 61), make_thread(60)), (None, None))

	def test_duplicates_allowed_setting_skips_the_check(self) :
		# Forums.duplicates = True means duplicates are allowed.
		self.store.forum.duplicates = True
		earlier = make_message("same text", message_id=50)
		self.forum.threads = [make_thread(50, first_message=earlier)]
		self.assertEqual(self.run_check(make_message("same text", 60), make_thread(60)), (None, None))

	def test_dissimilar_post_passes(self) :
		earlier = make_message("Selling my old keyboard", message_id=50)
		self.forum.threads = [make_thread(50, first_message=earlier)]
		result = self.run_check(make_message("Anyone up for a movie night on Friday?", 60), make_thread(60))
		self.assertEqual(result, (None, None))


class TestStaffAndEnabled(AutoModTestCase) :

	def test_staff_bypass(self) :
		self.assertEqual(self.automod.is_staff(make_message("x", staff=True).author), AutoModActions.ALLOW)
		self.assertIsNone(self.automod.is_staff(make_message("x").author))

	def test_enabled_for_tracked_forum_threads_only(self) :
		thread = make_thread(60, forum=self.forum)
		self.assertIs(self.automod.is_enabled(thread), self.forum)
		other = make_forum()
		other.id = 4444
		self.assertFalse(self.automod.is_enabled(make_thread(61, forum=other)))
		self.assertFalse(self.automod.is_enabled(MagicMock(spec=discord.TextChannel)))


class TestRunOrder(AutoModTestCase) :
	"""run() takes the first check that fires, in a fixed order; premium checks need premium."""

	def run_automod(self, message, premium) :
		access = SimpleNamespace(is_premium=lambda guild_id : premium)
		with patch.object(automod_module, "AccessControl", lambda : access), \
				patch.object(AutoMod, "check_action", new=AsyncMock(side_effect=lambda m, t, f, a, r : (a, r))) :
			return asyncio.run(self.automod.run(message))

	def setUp(self) :
		super().setUp()
		self.thread = make_thread(60, forum=self.forum)

	def test_short_wins_over_blacklist(self) :
		self.store.forum.minimum_characters = 50
		self.store.patterns[ForumPatterns.blacklist] = ["spam"]
		action, _ = self.run_automod(make_message("spam", 60, self.thread), premium=True)
		self.assertEqual(action, AutoModActions.SHORT)

	def test_staff_skip_every_check(self) :
		self.store.patterns[ForumPatterns.blacklist] = ["spam"]
		action, _ = self.run_automod(make_message("spam", 60, self.thread, staff=True), premium=True)
		self.assertEqual(action, AutoModActions.ALLOW)

	def test_patterns_need_premium(self) :
		self.store.patterns[ForumPatterns.block] = ["blocked"]
		self.store.forum.duplicates = True
		self.assertEqual(self.run_automod(make_message("blocked", 60, self.thread), premium=False)[0], None)
		self.assertEqual(self.run_automod(make_message("blocked", 60, self.thread), premium=True)[0],
		                 AutoModActions.BLOCK)

	def test_required_only_on_the_first_message(self) :
		self.store.patterns[ForumPatterns.required] = ["needed"]
		self.store.forum.duplicates = True
		self.assertEqual(self.run_automod(make_message("reply", 61, self.thread), premium=True)[0], None)
		self.assertEqual(self.run_automod(make_message("opening", 60, self.thread), premium=True)[0],
		                 AutoModActions.REQUIRED)


	def test_webhooks_are_left_alone(self) :
		self.store.patterns[ForumPatterns.blacklist] = ["spam"]
		message = make_message("spam", 61, self.thread)
		message.webhook_id, message.author = 5, SimpleNamespace(id=5)
		self.assertIsNone(self.run_automod(message, premium=True))

	def test_an_author_who_already_left(self) :
		self.store.patterns[ForumPatterns.blacklist] = ["spam"]
		message = make_message("spam", 61, self.thread)
		message.author = SimpleNamespace(id=5)
		self.assertEqual(self.run_automod(message, premium=True)[0], AutoModActions.BLOCK)


class TestLogging(AutoModTestCase) :
	"""Hits go through LogRouter, which never reports a missing log channel in public."""

	def check(self, action, wanted=True) :
		self.thread = make_thread(60, forum=self.forum)
		self.thread.name = "My post"
		message = make_message("the text", 61, self.thread)
		message.author.mention, message.author.send = "<@9>", AsyncMock()
		message.delete = AsyncMock()
		with patch.object(automod_module.LogRouter, "post", return_value=wanted) as post, \
				patch.object(automod_module, "Queue") as queue :
			queue.return_value.add.side_effect = lambda task, **_ : task.close()
			result = asyncio.run(self.automod.check_action(message, self.thread, self.forum, action, "why"))
		return result, post, message.delete.await_count

	def test_removed_and_logged(self) :
		for action, title in ((AutoModActions.BLOCK, "Forbidden Content"), (AutoModActions.SHORT, "Too Short"),
		                      (AutoModActions.REQUIRED, "Missing Required"), (AutoModActions.DUPLICATE, "Duplicate")) :
			for wanted in (True, False) :
				result, post, deleted = self.check(action, wanted)
				self.assertEqual((result, deleted), (False, 1))
			self.assertTrue(post.call_args.kwargs["carry_over"], "servers that never touched the Logging module")
			shown = str(post.call_args.args[2].view.to_components())
			for text in (title, "<@9>", "My post", "the text", "why") :
				self.assertIn(text, shown)

	def test_a_warning_stays_and_has_its_own_channel(self) :
		result, post, deleted = self.check(AutoModActions.WARN)
		self.assertEqual((result, deleted), (True, 0))
		self.assertEqual(post.call_args.kwargs["own_channel"], "AUTOMOD_WARN_LOG")
		self.assertIsNone(self.check(AutoModActions.WARN, wanted=False)[0])

	def test_nothing_to_do(self) :
		for action in (AutoModActions.ALLOW, None) :
			result, post, deleted = self.check(action)
			self.assertEqual((result, deleted, post.call_count), (True, 0, 0))


if __name__ == "__main__" :
	unittest.main()
