"""Tests for placeholders (classes/templating.py, classes/automation/context.py, overhaul item 06-1).

TestRender and the fit test are AgeVerifier's own, so both bots keep giving the same results.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from classes import templating
from classes.automation.context import MESSAGE_PLACEHOLDERS, member_context, member_mentions
from resources.configs.Limits import DISCORD_MESSAGE_LIMIT

MEMBER_ID = 123456789012345678


def fake_member(name="newbie") :
	return SimpleNamespace(id=MEMBER_ID, name=name, mention=f"<@{MEMBER_ID}>")


def fake_guild(name="Cats", member_count=42) :
	return SimpleNamespace(id=1, name=name, member_count=member_count)


class TestRender(unittest.TestCase) :

	def test_fills_in_known_placeholders(self) :
		self.assertEqual(templating.render("Hi {user}, welcome to {server}!", {"user" : "<@1>", "server" : "Cats"}),
		                 "Hi <@1>, welcome to Cats!")

	def test_leaves_unknown_and_unsafe_braces_alone(self) :
		text = "{rules} {0.__class__} { user } {"
		self.assertEqual(templating.render(text, {"user" : "x"}), text)

	def test_only_calls_lazy_values_that_are_used(self) :
		expensive = MagicMock(return_value="18")
		self.assertEqual(templating.render("{user}", {"user" : "a", "min_age" : expensive}), "a")
		expensive.assert_not_called()
		self.assertEqual(templating.render("{min_age} {min_age}", {"min_age" : expensive}), "18 18")
		expensive.assert_called_once()

	def test_no_template_is_an_empty_message(self) :
		self.assertEqual(templating.render(None, {}), "")
		self.assertEqual(templating.render("", {"user" : "a"}), "")

	def test_a_value_is_not_filled_in_again(self) :
		self.assertEqual(templating.render("{a}{b}", {"a" : "{b}", "b" : "{a}"}), "{b}{a}")
		# Regex replacement syntax in a value stays text too.
		self.assertEqual(templating.render("{a}", {"a" : r"\1 \g<0>"}), r"\1 \g<0>")


class TestFit(unittest.TestCase) :

	def test_fit_trims_with_an_ellipsis(self) :
		self.assertEqual(templating.fit("abcdef", 4), "abc…")
		self.assertEqual(templating.fit("abc", 4), "abc")

	def test_the_default_is_one_discord_message(self) :
		self.assertEqual(len(templating.fit("x" * 5000)), DISCORD_MESSAGE_LIMIT)
		self.assertEqual(templating.fit("x" * DISCORD_MESSAGE_LIMIT), "x" * DISCORD_MESSAGE_LIMIT)

	def test_no_room_is_empty(self) :
		self.assertEqual(templating.fit("abc", 0), "")
		self.assertEqual(templating.fit("abc", -5), "")


class TestMemberContext(unittest.TestCase) :

	def render(self, template, member=None, guild=None, **extra) :
		return templating.render(template, {**member_context(member or fake_member(), guild or fake_guild()), **extra})

	def test_the_shared_names(self) :
		self.assertEqual(self.render("{user}|{user_name}|{user_id}|{server}|{member_count}"),
		                 f"<@{MEMBER_ID}>|newbie|{MEMBER_ID}|Cats|42")

	def test_the_documented_names_are_the_ones_filled_in(self) :
		self.assertEqual(set(member_context(fake_member(), fake_guild())), set(MESSAGE_PLACEHOLDERS))

	def test_a_feature_adds_its_own(self) :
		self.assertEqual(self.render("{user_name}: ticket {ticket}", ticket=7), "newbie: ticket 7")

	def test_unknown_member_count_is_zero(self) :
		self.assertEqual(self.render("{member_count}", guild=fake_guild(member_count=None)), "0")

	def test_a_member_named_like_a_placeholder_stays_that_name(self) :
		self.assertEqual(self.render("Hi {user_name}", member=fake_member("{server}")), "Hi {server}")
		self.assertEqual(self.render("{server} {user_name}", guild=fake_guild("{user_name}")), "{user_name} newbie")

	def test_names_cannot_mention(self) :
		for name in ("@everyone", "@here", "<@&987654321098765432>", "<@987654321098765432>") :
			with self.subTest(name=name) :
				for text in (self.render("{user_name}", member=fake_member(name)),
				             self.render("{server}", guild=fake_guild(name))) :
					self.assertNotIn(name, text)
					self.assertEqual(text.replace("\u200b", ""), name, "it still reads the same")

	def test_ordinary_names_are_unchanged(self) :
		self.assertEqual(self.render("{user_name}", member=fake_member("snake_case.name")), "snake_case.name")

	def test_only_the_member_can_be_pinged(self) :
		self.assertEqual(member_mentions(fake_member()).to_dict(), {"parse" : [], "users" : [MEMBER_ID]})


if __name__ == "__main__" :
	unittest.main()
