"""Tests for api/forums.py (overhaul item 11-3): setting up forums, clean-up and keep-alive from the dashboard."""
import unittest
from unittest.mock import MagicMock, patch

import discord

from classes.discordcontrollers.forum.TagRules import RuleType
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Queue import Queue
from data.enums.CleanUpTypes import CleanUpTypes
from database.transactions.ForumCleanupTransactions import ForumCleanupTransactions
from database.transactions.ForumTagRuleTransactions import ForumTagRuleTransactions
from database.transactions.ForumTemplateTransactions import ForumTemplateTransactions
from database.transactions.ForumTransactions import ForumTransactions
from database.transactions.KeepAliveTransactions import KeepAliveTransactions
from resources.configs.ConfigMapping import ConfigMapping
from classes.kernel.ConfigData import ConfigData
from tests.test_modules.api_helpers import CATEGORY, FORUM, GUILD, NOWHERE, OTHER, OTHER_FORUM, OTHER_ROLE, \
	OTHER_TEXT, OTHER_THREAD, OWNER, ROLE, STAFF, SetupApiTestCase, SetupApiTests, TAG_A, TAG_B, TEXT, THREAD, VOICE

LIST, ONE = f"/forums/{GUILD}", f"/forums/{GUILD}/{FORUM}"
THEIRS, GONE = f"/forums/{GUILD}/{OTHER_FORUM}", f"/forums/{GUILD}/{NOWHERE}"
KEEP = f"/keepalive/{GUILD}"
REQUIRE = {"type" : "require", "minimum" : 2}
PATTERN = {"name" : "Ads", "pattern" : "free nitro", "action" : "BLOCK"}
WORD = {"pattern" : "Casino", "action" : "BLACKLIST"}


class TestForumRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("forums_router",)
	CALLS = [
		("GET", LIST, None), ("POST", LIST, {"forum_id" : str(FORUM)}), ("PUT", ONE, {"reminder" : "Hi"}), ("DELETE", ONE, None),
		("PUT", f"{ONE}/solved", {}), ("PUT", f"{ONE}/nudge", {"enabled" : True}), ("PUT", f"{ONE}/sla", {"enabled" : True}),
		("POST", f"{ONE}/patterns", WORD), ("DELETE", f"{ONE}/patterns/1", None),
		("POST", f"{ONE}/tagrules", REQUIRE), ("DELETE", f"{ONE}/tagrules/1", None),
		("POST", f"{ONE}/template", {"question" : "Which version?"}), ("DELETE", f"{ONE}/template/1", None),
		("PUT", f"{ONE}/cleanup/old", {"days" : 5}), ("DELETE", f"{ONE}/cleanup/old", None),
		("GET", KEEP, None), ("POST", KEEP, {"target_id" : str(THREAD)}), ("DELETE", f"{KEEP}/{THREAD}", None)]
	FOREIGN = [
		("POST", LIST, {"forum_id" : OTHER_FORUM}), ("PUT", THEIRS, {"reminder" : "Hi"}), ("DELETE", THEIRS, None),
		("PUT", f"{THEIRS}/solved", {"lock" : True}), ("PUT", f"{THEIRS}/nudge", {"enabled" : True}),
		("PUT", f"{THEIRS}/sla", {"enabled" : False}), ("PUT", f"{ONE}/sla", {"enabled" : True, "channel_id" : OTHER_TEXT}),
		("POST", f"{THEIRS}/patterns", WORD), ("DELETE", f"{THEIRS}/patterns/1", None), ("DELETE", f"{ONE}/patterns/1", None),
		("POST", f"{THEIRS}/tagrules", REQUIRE), ("DELETE", f"{THEIRS}/tagrules/1", None),
		("DELETE", f"{ONE}/tagrules/1", None),
		("POST", f"{ONE}/tagrules", {"type" : "alert", "tags" : ["Bug"], "role_id" : OTHER_ROLE}),
		("POST", f"{ONE}/tagrules", {"type" : "alert", "tags" : ["Bug"], "channel_id" : OTHER_TEXT}),
		("POST", f"{THEIRS}/template", {"question" : "Why?"}), ("DELETE", f"{THEIRS}/template/1", None),
		("PUT", f"{THEIRS}/cleanup/old", {"days" : 5}), ("DELETE", f"{THEIRS}/cleanup/old", None),
		("POST", KEEP, {"target_id" : OTHER_THREAD}), ("DELETE", f"{KEEP}/{OTHER_THREAD}", None)]

	def setUp(self) :
		super().setUp()
		ForumTransactions().add(FORUM, GUILD, "help")

	def make_foreign(self) :
		ForumTransactions().add(OTHER_FORUM, OTHER, "theirs")
		ForumTransactions().add_pattern(OTHER_FORUM, "x", "x", "BLACKLIST")
		ForumTagRuleTransactions().add(OTHER_FORUM, RuleType.REQUIRE, [], minimum=1)
		ForumTemplateTransactions().add(OTHER_FORUM, "Theirs?", True)
		ForumCleanupTransactions().add(OTHER_FORUM, CleanUpTypes.OLD, days=9)
		KeepAliveTransactions().add(OTHER_THREAD, OTHER, False, OWNER)

	def foreign_state(self) :
		answer = self.ok("GET", f"/forums/{OTHER}"), self.ok("GET", f"/keepalive/{OTHER}")
		self.assertEqual(len(answer[0]["forums"][0]["patterns"]), 1)
		return answer

	def forum(self) :
		return self.ok("GET", LIST)["forums"][0]

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	# == Forums ==

	def test_add_change_remove(self) :
		self.ok("DELETE", ONE)
		self.assertEqual(self.ok("GET", LIST)["forums"], [])
		self.refused("PUT", ONE, {"reminder" : "Hi"}, status=409, says="Add it first")
		made = self.ok("POST", LIST, {"forum_id" : str(FORUM)})
		self.assertEqual((made["id"], made["exists"], made["tags"][0]), (str(FORUM), True, {"id" : str(TAG_A), "name" : "Bug"}))
		changed = self.ok("PUT", ONE, {"reminder" : "Read the rules", "minimum_characters" : 20, "duplicates" : False})
		self.assertEqual((changed["reminder"], changed["minimum_characters"], changed["duplicates"]), ("Read the rules", 20, False))
		self.assertIsNone(self.ok("PUT", ONE, {"reminder" : None})["reminder"])
		self.assertEqual(self.forum()["minimum_characters"], 20, "what isn't sent stays")
		self.assertGreater(len(Queue().low_priority_queue), 0, "changes go to the change log")

	def test_only_forums(self) :
		for wrong in (TEXT, VOICE, CATEGORY, NOWHERE) :
			self.refused("POST", LIST, {"forum_id" : wrong}, status=404)

	def test_limits(self) :
		for body in ({"reminder" : "x" * 2000}, {"minimum_characters" : -1}, {"minimum_characters" : None},
		             {"duplicates" : "yes"}, {"name" : "x"}) :
			self.refused("PUT", ONE, body)
		self.assertIsNone(self.forum()["reminder"])

	def test_a_deleted_forum_can_still_be_removed(self) :
		self.guild.channels.remove(self.guild.get_channel(FORUM))
		self.assertFalse(self.forum()["exists"])
		self.refused("PUT", ONE, {"reminder" : "Hi"}, status=404)
		self.ok("DELETE", ONE)

	def test_premium(self) :
		with patch.object(AccessControl(), "premium", []) :
			for method, path, body in (("PUT", ONE, {"duplicates" : False}), ("PUT", f"{ONE}/sla", {"enabled" : False}),
			                           ("POST", f"{ONE}/patterns", PATTERN), ("PUT", f"{ONE}/cleanup/abandoned", {}),
			                           ("DELETE", f"{ONE}/cleanup/abandoned", None)) :
				self.refused(method, path, body, status=403, says="premium")
			self.ok("PUT", ONE, {"reminder" : "Hi"})
			for number in range(15) :
				self.ok("POST", f"{ONE}/patterns", {"pattern" : f"word{number}", "action" : "BLACKLIST"})
			self.refused("POST", f"{ONE}/patterns", WORD, says="limit of 15")
			word = self.forum()["patterns"][0]["id"]
			self.ok("DELETE", f"{ONE}/patterns/{word}")

	# == Solved, nudge, reply times ==

	def test_solved(self) :
		answer = self.ok("PUT", f"{ONE}/solved", {"lock" : True})
		self.assertEqual(answer["solved"], {"tag_id" : None, "lock" : True})
		answer = self.ok("PUT", f"{ONE}/solved", {"create_tag" : True})
		self.assertEqual((answer["solved"]["lock"], answer["note"], answer["tags"][-1]["name"]), (True, "", "Solved"))
		self.assertEqual(answer["solved"]["tag_id"], answer["tags"][-1]["id"])

	def test_nudge(self) :
		answer = self.ok("PUT", f"{ONE}/nudge", {"enabled" : True, "ask_days" : 5})["nudge"]
		self.assertEqual((answer["enabled"], answer["ask_days"], answer["stale_days"]), (True, 5, 4))
		self.assertIsNotNone(answer["tag_id"])
		self.refused("PUT", f"{ONE}/nudge", {"enabled" : True, "ask_days" : 91})
		self.guild.get_channel(FORUM).available_tags.clear()
		self.guild.get_channel(FORUM).create_tag.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		self.assertIn("Manage Channels", self.ok("PUT", f"{ONE}/nudge", {"enabled" : True})["note"])

	def test_reply_time_alerts(self) :
		self.refused("PUT", f"{ONE}/sla", {"enabled" : True}, says="Pick a")
		answer = self.ok("PUT", f"{ONE}/sla", {"enabled" : True, "hours" : 48, "channel_id" : str(TEXT)})
		self.assertEqual(answer["sla"], {"enabled" : True, "hours" : 48})
		self.assertEqual(self.ok("GET", LIST)["sla_channel_id"], str(TEXT))
		self.refused("PUT", f"{ONE}/sla", {"enabled" : True, "channel_id" : VOICE}, status=404)
		self.assertFalse(self.ok("PUT", f"{ONE}/sla", {"enabled" : False})["sla"]["enabled"])

	# == Patterns, tag rules, forms ==

	def test_patterns(self) :
		made = self.ok("POST", f"{ONE}/patterns", PATTERN)["patterns"]
		self.assertEqual([(p["name"], p["pattern"], p["action"]) for p in made], [("ads", "(free nitro)", "BLOCK")])
		made = self.ok("POST", f"{ONE}/patterns", WORD)["patterns"]
		self.assertEqual((made[1]["name"], made[1]["pattern"]), ("casino", "casino"))
		made = self.ok("POST", f"{ONE}/patterns", PATTERN | {"name" : "Code", "pattern" : r"code\S+"})["patterns"]
		self.assertIn(r"(code\S+)", [p["pattern"] for p in made])  # in lower case, \S would mean the opposite
		self.ok("DELETE", f"{ONE}/patterns/{made[-1]['id']}")
		for body, says in ((PATTERN | {"pattern" : "abc"}, "too short"), (PATTERN | {"pattern" : "(?=look)ahead"}, "valid regex"),
		                   (PATTERN | {"name" : " "}, "name"), (PATTERN | {"action" : "EXPLODE"}, ""), (WORD | {"pattern" : ""}, "")) :
			self.refused("POST", f"{ONE}/patterns", body, says=says)
		self.ok("DELETE", f"{ONE}/patterns/{made[0]['id']}")
		self.assertEqual(len(self.forum()["patterns"]), 1)

	def test_tag_rules(self) :
		add = lambda **body : self.ok("POST", f"{ONE}/tagrules", body)["tag_rules"]
		add(type="require", minimum=1)
		self.assertEqual([rule["minimum"] for rule in add(type="require", minimum=2)], [2], "there is one of these")
		self.assertEqual(add(type="forbid", tags=[str(TAG_A), "idea"])[1]["tags"], [str(TAG_A), str(TAG_B)])
		self.assertEqual(add(type="autotag", tags=["bug"], pattern="crash(es)?")[2]["pattern"], "crash(es)?")
		alert = add(type="alert", tags=["bug"], role_id=str(ROLE), channel_id=str(TEXT))[3]
		self.assertEqual((alert["role_id"], alert["channel_id"], alert["cooldown"]), (str(ROLE), str(TEXT), 10))
		for body, says in (({"type" : "forbid", "tags" : ["bug", "Bug"]}, "different"), ({"type" : "forbid", "tags" : ["bug"]}, "two or three"),
		                   ({"type" : "forbid", "tags" : []}, "two or three"),
		                   ({"type" : "autotag", "tags" : ["nope"], "pattern" : "crash"}, "#channel202 has no such tag"),
		                   ({"type" : "autotag", "tags" : [], "pattern" : "crash"}, "one tag"),
		                   ({"type" : "autotag", "tags" : ["bug"], "pattern" : "x"}, "5 to 100"),
		                   ({"type" : "autotag", "tags" : ["bug"], "pattern" : "(unclosed"}, "isn't valid"),
		                   ({"type" : "alert", "tags" : ["bug"]}, "Pick a role"), ({"type" : "require", "minimum" : 6}, ""),
		                   ({"type" : "alert", "tags" : ["bug"], "role_id" : ROLE, "cooldown" : 0}, "")) :
			with self.subTest(body) :
				self.refused("POST", f"{ONE}/tagrules", body, says=says)
		rules = self.forum()["tag_rules"]
		self.assertEqual(len(rules), 4)
		self.ok("DELETE", f"{ONE}/tagrules/{rules[0]['id']}")
		self.refused("DELETE", f"{ONE}/tagrules/{rules[0]['id']}", status=404)

	def test_form(self) :
		for number in range(5) :
			answer = self.ok("POST", f"{ONE}/template", {"question" : f"Question {number}?", "required" : False})
		self.assertEqual(answer["template"][0], {"number" : 1, "question" : "Question 0?", "required" : False})
		self.refused("POST", f"{ONE}/template", {"question" : "One more?"}, says="5 questions")
		self.refused("POST", f"{ONE}/template", {"question" : "x" * 101})
		self.assertEqual(self.ok("DELETE", f"{ONE}/template/1")["template"][0]["question"], "Question 1?")
		self.refused("DELETE", f"{ONE}/template/5", status=404)

	# == Clean-up and keep-alive ==

	def test_cleanup(self) :
		self.ok("PUT", f"{ONE}/cleanup/abandoned", {"days" : 5})
		self.ok("PUT", f"{ONE}/cleanup/old", {"days" : 5})
		answer = self.ok("PUT", f"{ONE}/cleanup/regex", {"days" : 7, "pattern" : "discord.gg"})
		self.assertEqual(answer["cleanup"], {"abandoned" : {"days" : None, "pattern" : None}, "old" : {"days" : 5, "pattern" : None},
		                                     "regex"     : {"days" : 7, "pattern" : "discord.gg"}})
		for kind, body in (("old", {}), ("old", {"days" : 0}), ("inactivity", {"days" : -1}), ("regex", {"days" : 7}),
		                   ("regex", {"days" : 7, "pattern" : "(unclosed"}), ("regex", {"pattern" : "discord.gg"}), ("nope", {})) :
			self.refused("PUT", f"{ONE}/cleanup/{kind}", body)
		self.ok("DELETE", f"{ONE}/cleanup/old")
		self.refused("DELETE", f"{ONE}/cleanup/old", status=404)
		ConfigData().add_key(GUILD, ConfigMapping.CLEANUP_ENABLED, "DISABLED", overwrite=True)
		self.refused("PUT", f"{ONE}/cleanup/old", {"days" : 5}, says="does not have clean-up enabled")
		self.refused("DELETE", f"{ONE}/cleanup/regex", says="does not have clean-up enabled")

	def test_keep_alive(self) :
		self.assertEqual(self.ok("POST", KEEP, {"target_id" : str(THREAD)}), {"id" : str(THREAD), "is_channel" : False})
		self.refused("POST", KEEP, {"target_id" : THREAD}, says="already kept alive")
		self.ok("POST", KEEP, {"target_id" : FORUM}, user=STAFF)
		self.assertEqual([t["id"] for t in self.ok("GET", KEEP)["targets"]], [str(THREAD), str(FORUM)])
		self.refused("POST", KEEP, {"target_id" : VOICE}, status=404)
		self.ok("DELETE", f"{KEEP}/{THREAD}")
		self.refused("DELETE", f"{KEEP}/{THREAD}", status=404)

	def test_an_archived_thread_of_another_server(self) :
		self.guild.fetch_channel.side_effect = discord.InvalidData("Guild ID resolved to a different guild")
		self.refused("POST", KEEP, {"target_id" : NOWHERE}, status=404)


if __name__ == "__main__" :
	unittest.main()
