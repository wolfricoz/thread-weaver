"""Tests for the regex checks used by /forum patterns and /cleanup regex (classes/support/regex.py).

The command tests check that a failed check stops the command (nothing saved, one error reply), and that
/cleanup regex saves the pattern the user typed. Discord and the database are stubbed out.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from discord.app_commands import Choice

from database.database import create_bot_database

# Importing these cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from modules import CleanUp as cleanup_module  # noqa: E402
from modules import Forums as forums_module  # noqa: E402

from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.support.regex import first_match, stored_pattern, verify_regex_length, verify_regex_pattern
from resources.configs.Limits import REGEX_MAX_LIMIT, REGEX_MIN_LIMIT


class TestRegexLength(unittest.TestCase) :

	def test_limits_are_inclusive(self) :
		self.assertTrue(verify_regex_length("x" * REGEX_MIN_LIMIT))
		self.assertTrue(verify_regex_length("x" * REGEX_MAX_LIMIT))

	def test_too_short_is_refused(self) :
		# Before 01-5 the check read `MIN < len > MAX`, so a too-short pattern passed.
		self.assertFalse(verify_regex_length("x" * (REGEX_MIN_LIMIT - 1)))
		self.assertFalse(verify_regex_length(""))

	def test_too_long_is_refused(self) :
		self.assertFalse(verify_regex_length("x" * (REGEX_MAX_LIMIT + 1)))


class TestRegexPattern(unittest.TestCase) :

	def test_valid_pattern_compiles(self) :
		self.assertTrue(verify_regex_pattern(r"free\s+nitro"))

	def test_invalid_pattern_is_refused(self) :
		self.assertIs(verify_regex_pattern(r"(unclosed"), False)

	def test_what_only_python_understands_is_refused(self) :
		"""Patterns run on re2, which has no look-arounds or back-references."""
		for pattern in (r"(?=nitro)free", r"(?<!no )spam", r"(ab)\1") :
			self.assertIs(verify_regex_pattern(pattern), False, pattern)


class TestStoredPatterns(unittest.TestCase) :
	"""first_match() keeps working with a pattern that was saved before it was checked properly."""

	def test_a_bad_pattern_skips_only_itself_and_is_logged_once(self) :
		stored_pattern.cache_clear()
		patterns = [r"(free\s+nitro)", r"((?=bad)bad word)", r"(scam)"]
		with self.assertLogs(level="WARNING") as logs :
			self.assertEqual(first_match(patterns, "a SCAM").group(0), "SCAM")
			self.assertEqual(first_match(patterns, "Free  Nitro here").group(0), "Free  Nitro")
			self.assertIsNone(first_match(patterns, "bad word"))
		self.assertEqual(len(logs.output), 1)
		self.assertIn("bad word", logs.output[0])

	def test_the_first_place_in_the_text_wins(self) :
		self.assertEqual(first_match(["(two)", "(one)"], "one two").group(0), "one")

	def test_patterns_that_only_work_alone(self) :
		with patch("classes.support.regex.verify_regex_pattern", return_value=False) :
			self.assertEqual(first_match(["(two)", "(one)"], "one two").group(0), "one")
			self.assertIsNone(first_match(["(two)", "(one)"], "three"))

	def test_nothing_to_look_for(self) :
		self.assertIsNone(first_match([], "text"))


class CommandTestCase(unittest.TestCase) :
	FORUM = SimpleNamespace(id=55, name="forum", mention="<#55>")

	def setUp(self) :
		self.replies, self.saved = [], []
		self.interaction = SimpleNamespace(guild=SimpleNamespace(id=1), channel=None)
		select = AsyncMock(return_value=([self.FORUM], self.interaction))
		reply = AsyncMock(side_effect=lambda i, text, **kw : self.replies.append(text))
		cleanup_store = SimpleNamespace(add=lambda forum_id, key, days=None, extra=None : self.saved.append(extra))
		pattern_controller = SimpleNamespace(
			check_forum_in_config=lambda forum_id : True,
			add_pattern=AsyncMock(side_effect=lambda i, forum, name, pattern, action : self.saved.append(pattern)))
		self.patches = [
			patch.object(cleanup_module.ForumController, "select_forums", select),
			patch.object(cleanup_module, "send_response", reply),
			patch.object(forums_module, "send_response", reply),
			patch.object(cleanup_module, "ForumCleanupTransactions", lambda : cleanup_store),
			patch.object(cleanup_module, "ForumPatternController", lambda guild_id : pattern_controller),
			patch.object(forums_module, "ForumPatternController", lambda guild_id : pattern_controller),
			patch.object(ConfigData, "get_toggle", lambda *a, **kw : True),
		]
		for p in self.patches :
			p.start()

	def tearDown(self) :
		for p in self.patches :
			p.stop()


class TestCleanupRegexCommand(CommandTestCase) :

	def run_regex(self, pattern, days=7) :
		cog = cleanup_module.CleanUp(bot=None)
		asyncio.run(cog.regex.callback(cog, self.interaction, Choice(name="add", value="add"), pattern, days))

	def test_valid_pattern_saves_the_text(self) :
		# Before 01-5 the compiled pattern object was saved instead of the text.
		self.run_regex(r"discord\.gg/\w+")
		self.assertEqual(self.saved, [r"discord\.gg/\w+"])
		self.assertEqual(len(self.replies), 1)
		self.assertIn("older than 7 days will be deleted", self.replies[0])

	def test_failed_checks_stop_the_command(self) :
		for pattern in (None, "abc", "x" * (REGEX_MAX_LIMIT + 1), "(unclosed", "(?=look)ahead") :
			with self.subTest(pattern=pattern) :
				self.saved.clear()
				self.replies.clear()
				self.run_regex(pattern)
				self.assertEqual(self.saved, [])
				self.assertEqual(len(self.replies), 1)
				self.assertNotIn("will be deleted", self.replies[0])


class TestForumPatternsCommand(CommandTestCase) :

	def run_add(self, pattern) :
		cog = forums_module.Forums(bot=None)
		asyncio.run(cog.add_pattern.callback(cog, self.interaction, Choice(name="add", value="add"), "rule", pattern,
		                                     Choice(name="BLOCK", value="BLOCK")))

	def test_valid_pattern_is_added(self) :
		self.run_add(r"free\s+nitro")
		self.assertEqual(self.saved, [r"(free\s+nitro)"])

	def test_failed_checks_stop_the_command(self) :
		for pattern in ("abc", "(unclosed", "(?=look)ahead") :
			with self.subTest(pattern=pattern) :
				self.saved.clear()
				self.replies.clear()
				self.run_add(pattern)
				self.assertEqual(self.saved, [])
				self.assertEqual(len(self.replies), 1)


if __name__ == "__main__" :
	unittest.main()
