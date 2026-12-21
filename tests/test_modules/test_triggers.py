"""Tests for the trigger matcher (classes/automation/Triggers.py, overhaul item 06-2).

Every match type, the channel and role limits, and the patterns that must be refused before they are saved.
"""
import time
import unittest
from types import SimpleNamespace

from classes.automation.Triggers import BadPattern, MatchType, Trigger, matching
from resources.configs.Limits import REGEX_MAX_LIMIT, REGEX_MIN_LIMIT

CHANNEL, OTHER_CHANNEL, THREAD = 10, 11, 100
ROLE, OTHER_ROLE = 20, 21


def message(text="hello", channel=CHANNEL, parent=None, roles=()) :
	where = SimpleNamespace(id=channel) if parent is None else SimpleNamespace(id=channel, parent_id=parent)
	return SimpleNamespace(content=text, channel=where,
	                       author=SimpleNamespace(roles=[SimpleNamespace(id=role) for role in roles]))


class TestMatchTypes(unittest.TestCase) :

	def check(self, match_type, pattern, hits, misses) :
		trigger = Trigger(match_type, pattern)
		for text in hits :
			with self.subTest(match_type=match_type, text=text) :
				self.assertTrue(trigger.matches_text(text))
		for text in misses :
			with self.subTest(match_type=match_type, text=text) :
				self.assertFalse(trigger.matches_text(text))

	def test_contains(self) :
		self.check(MatchType.CONTAINS, "Free Nitro", ["free nitro", "get FREE NITRO now", "xfree nitrox"],
		           ["free  nitro", "nitro", ""])

	def test_exact(self) :
		self.check(MatchType.EXACT, "!Rules", ["!rules", "!RULES", "  !rules\n"], ["!rules please", "rules", ""])

	def test_starts_with(self) :
		self.check(MatchType.STARTS_WITH, "how do I", ["How do I join?", " how do i"], ["so how do I join?", "how"])

	def test_regex(self) :
		self.check(MatchType.REGEX, r"\bfree\s+nitro\b", ["get FREE   nitro here", "free nitro"],
		           ["xfree nitro", "free nitrous"])

	def test_regex_characters_are_plain_text_in_the_other_types(self) :
		self.check(MatchType.CONTAINS, "a.c (", ["xa.c (x"], ["abc ("])

	def test_case_is_ignored_outside_english_too(self) :
		self.check(MatchType.CONTAINS, "STRASSE ÉTÉ", ["straße été"], ["strase été"])
		self.check(MatchType.REGEX, "ПРИВЕТ", ["привет"], ["пока"])

	def test_a_stored_value_works_as_the_type(self) :
		self.assertTrue(Trigger("starts_with", "hi").matches_text("hi there"))
		with self.assertRaises(ValueError) :
			Trigger("sounds_like", "hi")


class TestRefusedPatterns(unittest.TestCase) :

	def reason(self, match_type, pattern) -> str :
		with self.assertRaises(BadPattern) as caught :
			Trigger(match_type, pattern)
		return str(caught.exception)

	def test_a_broken_regex(self) :
		self.assertEqual(self.reason(MatchType.REGEX, "(unclosed"), "That regex doesn't work: `missing ): (unclosed`.")

	def test_what_re2_cannot_do_is_explained(self) :
		for pattern in ("(?=free)nitro", "(?<!not )free", r"(free) \1") :
			with self.subTest(pattern=pattern) :
				self.assertIn("aren't supported", self.reason(MatchType.REGEX, pattern))

	def test_regex_length(self) :
		Trigger(MatchType.REGEX, "x" * REGEX_MIN_LIMIT)
		Trigger(MatchType.REGEX, "x" * REGEX_MAX_LIMIT)
		for length in (0, REGEX_MIN_LIMIT - 1, REGEX_MAX_LIMIT + 1) :
			with self.subTest(length=length) :
				self.assertIn(f"this is {length}.", self.reason(MatchType.REGEX, "x" * length))

	def test_text_length(self) :
		Trigger(MatchType.EXACT, "k")
		Trigger(MatchType.EXACT, "x" * REGEX_MAX_LIMIT)
		self.assertIn("at most", self.reason(MatchType.CONTAINS, "x" * (REGEX_MAX_LIMIT + 1)))
		# An empty text would be in every message.
		for pattern in ("", "  \n") :
			self.assertIn("empty", self.reason(MatchType.CONTAINS, pattern))

	def test_a_short_regex_that_is_slow_to_run(self) :
		for pattern in ("(.{1,30}){1,30}x", r"(\p{L}+\s?){1,60}z", "(a|b).{300}z") :
			with self.subTest(pattern=pattern) :
				self.assertIn("too heavy", self.reason(MatchType.REGEX, pattern))

	def test_ordinary_patterns_are_not_too_heavy(self) :
		for pattern in (r"https?://(www\.)?[\w.-]+\.(com|net|org)/\S*", r"[^\x00-\x7F]{3,}", r"\d{17,20}", r"\p{L}+!",
		                r"\b(nitro|free|gift|steam|discord|giveaway|airdrop|skins|bonus|prize)\b") :
			with self.subTest(pattern=pattern) :
				Trigger(MatchType.REGEX, pattern)

	def test_an_unusable_character(self) :
		self.assertIn("can't be used", self.reason(MatchType.REGEX, "\ud800abcd"))

	def test_the_reason_cannot_ping(self) :
		self.assertNotIn("@everyone", self.reason(MatchType.REGEX, "(@everyone"))

	def test_the_pattern_to_store(self) :
		self.assertEqual(Trigger(MatchType.CONTAINS, "  Hello ").pattern, "Hello")
		# A space can matter in a regex.
		self.assertEqual(Trigger(MatchType.REGEX, " hello ").pattern, " hello ")


class TestLimits(unittest.TestCase) :

	def hits(self, trigger, **where) -> bool :
		return matching([trigger], message(**where)) == [trigger]

	def test_no_limits_is_everywhere_and_everyone(self) :
		self.assertTrue(self.hits(Trigger(MatchType.EXACT, "hello")))

	def test_channels(self) :
		trigger = Trigger(MatchType.EXACT, "hello", channels=[CHANNEL])
		self.assertTrue(self.hits(trigger, channel=CHANNEL))
		self.assertFalse(self.hits(trigger, channel=OTHER_CHANNEL))
		self.assertTrue(self.hits(trigger, channel=THREAD, parent=CHANNEL), "a thread counts as its channel")
		self.assertFalse(self.hits(trigger, channel=THREAD, parent=OTHER_CHANNEL))
		self.assertTrue(self.hits(Trigger(MatchType.EXACT, "hello", channels=[THREAD]), channel=THREAD, parent=CHANNEL))

	def test_roles(self) :
		trigger = Trigger(MatchType.EXACT, "hello", roles=[ROLE])
		self.assertTrue(self.hits(trigger, roles=[OTHER_ROLE, ROLE]))
		self.assertFalse(self.hits(trigger, roles=[OTHER_ROLE]))
		self.assertFalse(self.hits(trigger))

	def test_both_limits_must_hold(self) :
		trigger = Trigger(MatchType.EXACT, "hello", channels=[CHANNEL], roles=[ROLE])
		self.assertTrue(self.hits(trigger, roles=[ROLE]))
		self.assertFalse(self.hits(trigger, channel=OTHER_CHANNEL, roles=[ROLE]))
		self.assertFalse(self.hits(trigger, roles=[OTHER_ROLE]))

	def test_an_author_without_roles(self) :
		# Webhooks and DMs have a User, which has no roles.
		sent = message()
		sent.author = SimpleNamespace(id=1)
		everyone, limited = Trigger(MatchType.EXACT, "hello"), Trigger(MatchType.EXACT, "hello", roles=[ROLE])
		self.assertEqual(matching([everyone, limited], sent), [everyone])


class TestMatching(unittest.TestCase) :

	def test_every_match_in_order_with_its_key(self) :
		triggers = [Trigger(MatchType.CONTAINS, "world", key=1), Trigger(MatchType.EXACT, "world", key=2),
		            Trigger(MatchType.REGEX, "h.llo", key=3)]
		self.assertEqual([trigger.key for trigger in matching(triggers, message("Hello world"))], [1, 3])

	def test_a_message_without_text_never_matches(self) :
		self.assertEqual(matching([Trigger(MatchType.REGEX, "(.*)*")], message("")), [])

	def test_no_triggers(self) :
		self.assertEqual(matching([], message()), [])

	def test_cheap_enough_for_every_message(self) :
		triggers = [Trigger(MatchType.CONTAINS, f"some phrase {i}") for i in range(100)]
		triggers += [Trigger(MatchType.REGEX, rf"\bword{i}\s+\w+@\w+\b") for i in range(100)]
		long_message = message("the quick brown fox jumps over a lazy dog " * 47)
		start = time.perf_counter()
		for _ in range(10) :
			self.assertEqual(matching(triggers, long_message), [])
		# About 1 ms each here; the bound is loose so a busy machine doesn't fail it.
		self.assertLess((time.perf_counter() - start) / 10, 0.05)


if __name__ == "__main__" :
	unittest.main()
