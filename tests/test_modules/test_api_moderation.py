"""Tests for api/moderation.py and api/safety.py (overhaul item 11-3): automod rules, case settings, escalation, staff
groups, anti-nuke, panic mode and raid detection from the dashboard."""
import unittest

import discord

from classes.kernel import Modules, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.moderation import PunishmentDMs
from classes.safety import AntiNuke
from classes.utility import ChannelLocks
from data.enums.Cases import CaseType
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from database.transactions.EscalationTransactions import EscalationTransactions
from database.transactions.StaffScopeTransactions import StaffScopeTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.api_helpers import BOT, CATEGORY, GUILD, MEMBER, NOWHERE, OTHER, OTHER_ROLE, \
	OTHER_TEXT, OWNER, ROLE, STAFF, STAFF_ROLE, SetupApiTestCase, SetupApiTests, TEXT, THREAD, VOICE, member
from unittest.mock import patch

AUTOMOD, CASES, STAFF_PATH, SAFE = f"/automod/{GUILD}", f"/moderation/{GUILD}", f"/staff/{GUILD}", f"/safety/{GUILD}"
WORDS = {"kind" : "words", "settings" : {"words" : ["casino*"]}}
OTHER_MEMBER = 1500
OWNER_ONLY = "Only the server owner"


class TestModerationRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("moderation_router",)
	CALLS = [
		("GET", AUTOMOD, None), ("POST", f"{AUTOMOD}/rules", WORDS), ("PUT", f"{AUTOMOD}/rules/1", {"enabled" : False}),
		("DELETE", f"{AUTOMOD}/rules/1", None), ("PUT", f"{AUTOMOD}/retention", {"days" : 90}),
		("GET", CASES, None), ("PUT", CASES, {"require_reason" : True}),
		("PUT", f"{CASES}/escalation/5", {"action" : "kick"}), ("DELETE", f"{CASES}/escalation/5", None),
		("GET", STAFF_PATH, None), ("POST", f"{STAFF_PATH}/moderator/roles", {"role_id" : str(ROLE)}),
		("DELETE", f"{STAFF_PATH}/roles/{ROLE}", None), ("PUT", f"{STAFF_PATH}/admin/scopes/tags.manage", {"allowed" : True}),
		("POST", f"{STAFF_PATH}/admin/reset", None), ("POST", f"{STAFF_PATH}/admin/channels", {"channel_id" : str(TEXT)}),
		("DELETE", f"{STAFF_PATH}/admin/channels", None), ("DELETE", f"{STAFF_PATH}/admin/channels/{TEXT}", None)]
	FOREIGN = [
		("PUT", f"{AUTOMOD}/rules/1", {"enabled" : False}), ("DELETE", f"{AUTOMOD}/rules/1", None),
		("POST", f"{AUTOMOD}/rules", WORDS | {"role_ids" : [OTHER_ROLE]}),
		("POST", f"{AUTOMOD}/rules", WORDS | {"channel_ids" : [OTHER_TEXT]}),
		("DELETE", f"{CASES}/escalation/7", None),
		("POST", f"{STAFF_PATH}/moderator/roles", {"role_id" : OTHER_ROLE}), ("DELETE", f"{STAFF_PATH}/roles/{OTHER_ROLE}", None),
		("POST", f"{STAFF_PATH}/moderator/channels", {"channel_id" : OTHER_TEXT}),
		("DELETE", f"{STAFF_PATH}/moderator/channels/{OTHER_TEXT}", None)]

	def make_foreign(self) :
		self.theirs = self.ok("POST", f"/automod/{OTHER}/rules", WORDS)
		self.assertEqual(self.theirs["id"], "1")
		EscalationTransactions().set(OTHER, 7, "kick", None)
		StaffScopeTransactions().set_role(OTHER, OTHER_ROLE, "moderator", commands="tags.manage", channels=str(OTHER_TEXT))

	def foreign_state(self) :
		self.assertEqual(len(AutoModRuleTransactions().for_server(GUILD)), 0)
		StaffScopes.clear_cache()
		return [self.ok("GET", f"/{name}/{OTHER}") for name in ("automod", "moderation", "staff")]

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	# == Automod ==

	def test_automod_rules(self) :
		made = self.ok("POST", f"{AUTOMOD}/rules", WORDS | {"action" : "timeout", "duration" : 600, "role_ids" : [str(ROLE)],
		                                                    "channel_ids" : [str(TEXT)], "enabled" : False})
		self.assertEqual((made["settings"], made["action"], made["duration"], made["role_ids"], made["channel_ids"], made["enabled"]),
		                 ({"words" : ["casino*"], "regexes" : []}, "timeout", 600, [str(ROLE)], [str(TEXT)], False))
		path = f"{AUTOMOD}/rules/{made['id']}"
		changed = self.ok("PUT", path, {"settings" : {"regexes" : ["free nitro"]}, "enabled" : True})
		self.assertEqual(changed["settings"], {"words" : ["casino*"], "regexes" : ["free nitro"]})
		self.assertEqual((changed["duration"], changed["enabled"]), (600, True), "what isn't sent stays")
		self.assertIsNone(self.ok("PUT", path, {"action" : "warn"})["duration"])
		listed = self.ok("GET", AUTOMOD)
		self.assertEqual([rule["id"] for rule in listed["rules"]], [made["id"]])
		self.ok("DELETE", path)
		self.refused("DELETE", path, status=404)

	def test_every_kind_of_rule_can_be_made(self) :
		examples = {"words" : {"words" : ["casino"]}}
		for kind in self.ok("GET", AUTOMOD)["kinds"] :
			with self.subTest(kind["kind"]) :
				made = self.ok("POST", f"{AUTOMOD}/rules", {"kind" : kind["kind"], "settings" : examples.get(kind["kind"], {}),
				                                            "channel_ids" : [TEXT]})
				self.assertEqual(set(made["settings"]), {field["key"] for field in kind["fields"]})
				self.assertEqual(made["channel_ids"], [str(TEXT)])

	def test_automod_refusals(self) :
		rule = f"{AUTOMOD}/rules/{self.ok('POST', f'{AUTOMOD}/rules', WORDS)['id']}"
		for body, says in (({"kind" : "nope"}, "kind of rule"), ({"kind" : "words"}, "at least one word"),
		                   (WORDS | {"duration" : 600}, "Only a timeout"), (WORDS | {"action" : "ban"}, ""),
		                   (WORDS | {"action" : "timeout", "duration" : 5}, "between 1 minute"),
		                   ({"kind" : "words", "settings" : {"words" : "casino"}}, ""), ({"kind" : "words", "settings" : {"words" : 5}}, "list"),
		                   ({"kind" : "words", "settings" : {"nope" : ["x"]}}, "no setting"),
		                   ({"kind" : "words", "settings" : {"regexes" : ["(unclosed"]}}, ""),
		                   ({"kind" : "words", "settings" : {"words" : ["x" * 99] * 1 + [f"{i}" + "x" * 90 for i in range(60)]}}, "characters"),
		                   ({"kind" : "caps", "settings" : {"percent" : 900}}, "must be a number"),
		                   (WORDS | {"role_ids" : [ROLE] * 26}, "")) :
			with self.subTest(str(body)[:80]) :
				self.refused("POST", f"{AUTOMOD}/rules", body, says=says)
		self.refused("PUT", rule, {"duration" : 600}, says="Only a timeout")
		self.assertEqual(len(self.ok("GET", AUTOMOD)["rules"]), 1)

	def test_retention(self) :
		self.assertEqual(self.ok("PUT", f"{AUTOMOD}/retention", {"days" : 90}), {"retention_days" : 90})
		self.assertEqual(self.ok("GET", AUTOMOD)["retention_days"], 90)
		for days in (29, 731, None) :
			self.refused("PUT", f"{AUTOMOD}/retention", {"days" : days})

	# == Cases ==

	def test_case_settings(self) :
		answer = self.ok("PUT", CASES, {"require_reason" : True, "points" : {"warn" : 0, "kick" : 5},
		                                "messages" : {"warn" : {"send" : False}, "kick" : {"text" : "Bye {user}"}}})
		self.assertEqual((answer["require_reason"], answer["points"]), (True, {"warn" : 0, "timeout" : 2, "kick" : 5}))
		self.assertEqual((answer["messages"]["warn"]["send"], answer["messages"]["kick"]["text"]), (False, "Bye {user}"))
		answer = self.ok("PUT", CASES, {"messages" : {"kick" : {"text" : ""}}})
		self.assertEqual(answer["messages"]["kick"]["text"], PunishmentDMs.DEFAULT_TEXTS[CaseType.KICK])
		for body in ({"points" : {"warn" : 101}}, {"points" : {"note" : 1}}, {"messages" : {"kick" : {"text" : "x" * 1501}}},
		             {"messages" : {"note" : {"send" : True}}}, {"points" : {"ban" : 1}}) :
			self.refused("PUT", CASES, body)

	def test_escalation(self) :
		answer = self.ok("PUT", f"{CASES}/escalation/3", {"action" : "timeout", "duration" : 3600})
		self.assertEqual((answer["steps"], answer["note"]), ([{"points" : 3, "action" : "timeout", "duration" : 3600}], ""))
		self.assertEqual(len(self.ok("PUT", f"{CASES}/escalation/3", {"action" : "kick"})["steps"]), 1, "it is replaced")
		self.guild.me.guild_permissions = discord.Permissions.none()
		self.assertIn("permission for that", self.ok("PUT", f"{CASES}/escalation/9", {"action" : "kick"})["note"])
		for points, body, says in ((5, {"action" : "timeout"}, "needs a"), (5, {"action" : "kick", "duration" : 60}, "can't have one"),
		                           (5, {"action" : "timeout", "duration" : 0}, "1 minute"), (5, {"action" : "warn"}, ""),
		                           (0, {"action" : "kick"}, "1 to 1000"), (1001, {"action" : "kick"}, "1 to 1000")) :
			self.refused("PUT", f"{CASES}/escalation/{points}", body, says=says)
		for points in range(20, 28) :
			EscalationTransactions().set(GUILD, points, "kick", None)
		self.refused("PUT", f"{CASES}/escalation/5", {"action" : "kick"}, says="10 steps")
		self.assertEqual(len(self.ok("DELETE", f"{CASES}/escalation/3")["steps"]), 9)

	# == Staff groups ==

	def test_staff_groups(self) :
		answer = self.ok("POST", f"{STAFF_PATH}/moderator/roles", {"role_id" : str(STAFF_ROLE)})
		self.assertIn("first staff group", answer["message"])
		self.assertIn("@role302", answer["message"], "names instead of mentions")
		self.assertEqual(answer["groups"][0]["role_ids"], [str(STAFF_ROLE)])
		self.assertNotIn("feeds.manage", answer["groups"][0]["scopes"])
		scopes = f"{STAFF_PATH}/moderator/scopes"
		self.assertIn("feeds.manage", self.ok("PUT", f"{scopes}/feeds.manage", {"allowed" : True})["groups"][0]["scopes"])
		self.refused("PUT", f"{scopes}/feeds.manage", {"allowed" : True}, says="already")
		self.refused("PUT", f"{scopes}/nope", {"allowed" : True}, says="from the list")
		self.assertNotIn("feeds.manage", self.ok("POST", f"{STAFF_PATH}/moderator/reset", status=200)["groups"][0]["scopes"])
		channels = f"{STAFF_PATH}/moderator/channels"
		self.ok("POST", channels, {"channel_id" : str(TEXT)})
		self.assertEqual(self.ok("POST", channels, {"channel_id" : CATEGORY})["groups"][0]["channel_ids"], [str(TEXT), str(CATEGORY)])
		self.refused("POST", channels, {"channel_id" : VOICE}, status=404)
		self.guild.channels.remove(self.guild.get_channel(CATEGORY))
		self.ok("DELETE", f"{channels}/{CATEGORY}")
		self.refused("DELETE", f"{channels}/{TEXT}", says="only channel")
		self.assertIsNone(self.ok("DELETE", channels)["groups"][0]["channel_ids"])
		self.guild.roles.remove(self.guild.get_role(STAFF_ROLE))
		self.assertIn("last staff group", self.ok("DELETE", f"{STAFF_PATH}/roles/{STAFF_ROLE}")["message"])

	def test_only_the_owner_changes_staff_groups(self) :
		self.ok("POST", f"{STAFF_PATH}/moderator/roles", {"role_id" : str(STAFF_ROLE)})
		for method, path, body in self.CALLS :
			if path.startswith(STAFF_PATH) and method != "GET" :
				self.refused(method, path, body, user=STAFF, status=403, says=OWNER_ONLY)
		self.ok("GET", STAFF_PATH, user=STAFF)
		self.refused("POST", f"{STAFF_PATH}/king/roles", {"role_id" : ROLE})
		self.refused("POST", f"{STAFF_PATH}/admin/roles", {"role_id" : GUILD}, says="@everyone")

	def test_staff_groups_count_for_the_other_routes(self) :
		self.ok("GET", AUTOMOD, user=STAFF)
		self.ok("POST", f"{STAFF_PATH}/moderator/roles", {"role_id" : str(ROLE)})
		self.refused("GET", AUTOMOD, user=STAFF, status=403)  # Administrator no longer counts
		self.refused("GET", AUTOMOD, user=MEMBER, status=403)
		self.ok("PUT", f"{STAFF_PATH}/moderator/scopes/automod.manage", {"allowed" : True})
		self.ok("GET", AUTOMOD, user=MEMBER)
		self.ok("POST", f"{STAFF_PATH}/moderator/channels", {"channel_id" : str(TEXT)})
		self.ok("GET", AUTOMOD, user=MEMBER)


class TestSafetyRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("safety_router",)
	CALLS = [
		("GET", SAFE, None), ("PUT", SAFE, {"panic_max_hours" : 5}), ("PUT", f"{SAFE}/antinuke", {"enabled" : True}),
		("POST", f"{SAFE}/antinuke/trusted", {"member_id" : str(MEMBER)}), ("DELETE", f"{SAFE}/antinuke/trusted/{MEMBER}", None),
		("PUT", f"{SAFE}/raid", {"enabled" : True}), ("POST", f"{SAFE}/raid/channels", {"channel_id" : str(TEXT)}),
		("DELETE", f"{SAFE}/raid/channels/{TEXT}", None)]
	FOREIGN = [
		("PUT", SAFE, {"alert_channel_id" : OTHER_TEXT}), ("POST", f"{SAFE}/antinuke/trusted", {"member_id" : OTHER_MEMBER}),
		("DELETE", f"{SAFE}/antinuke/trusted/{OTHER_MEMBER}", None),
		("POST", f"{SAFE}/raid/channels", {"channel_id" : OTHER_TEXT}), ("DELETE", f"{SAFE}/raid/channels/{OTHER_TEXT}", None)]

	def make_foreign(self) :
		member(self.other, OTHER_MEMBER, discord.Permissions.none(), [])
		AntiNukeTransactions().trust(OTHER, OTHER_MEMBER, OWNER)
		ConfigData().add_to_id_list(OTHER, ConfigMapping.RAID_CHANNELS, OTHER_TEXT)

	def foreign_state(self) :
		answer = self.ok("GET", f"/safety/{OTHER}")
		self.assertEqual((answer["antinuke"]["trusted_ids"], answer["raid"]["channel_ids"]), ([str(OTHER_MEMBER)], [str(OTHER_TEXT)]))
		return answer

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_only_the_owner_changes_the_protection(self) :
		for method, path, body in self.CALLS[1 : 5] :
			with self.subTest(path) :
				self.refused(method, path, body, user=STAFF, status=403, says=OWNER_ONLY)
		self.assertFalse(AntiNuke.is_on(GUILD))
		self.assertEqual(AntiNuke.trusted(GUILD), [])
		self.ok("GET", SAFE, user=STAFF)
		self.ok("PUT", f"{SAFE}/raid", {"enabled" : True}, user=STAFF)

	def test_the_owners_settings(self) :
		answer = self.ok("PUT", SAFE, {"alert_channel_id" : str(TEXT), "panic_max_hours" : 12})
		self.assertEqual((answer["alert_channel_id"], answer["panic"]), (str(TEXT), {"on" : False, "max_hours" : 12}))
		answer = self.ok("PUT", SAFE, {"alert_channel_id" : None})
		self.assertEqual((answer["alert_channel_id"], answer["panic"]["max_hours"]), (None, 12))
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions.none()
		self.refused("PUT", SAFE, {"alert_channel_id" : TEXT}, says="I need View Channel")
		for body in ({"panic_max_hours" : 169}, {"panic_max_hours" : -1}, {"nope" : 1}) :
			self.refused("PUT", SAFE, body)

	def test_antinuke(self) :
		answer = self.ok("PUT", f"{SAFE}/antinuke", {"enabled" : True, "limits" : {"kick" : 9, "ban" : 0}, "responses" : {"kick" : "alert"}})
		found = {threat["threat"] : (threat["limit"], threat["response"]) for threat in answer["antinuke"]["threats"]}
		self.assertEqual((answer["antinuke"]["enabled"], found["kick"], found["ban"][0]), (True, (9, "alert"), 0))
		for body in ({"limits" : {"kick" : 101}}, {"limits" : {"nope" : 1}}, {"responses" : {"kick" : "ban"}}) :
			self.refused("PUT", f"{SAFE}/antinuke", body)

	def test_the_trusted_list(self) :
		trusted = f"{SAFE}/antinuke/trusted"
		self.assertEqual(self.ok("POST", trusted, {"member_id" : str(MEMBER)})["antinuke"]["trusted_ids"], [str(MEMBER)])
		self.refused("POST", trusted, {"member_id" : MEMBER}, says="already")
		self.refused("POST", trusted, {"member_id" : BOT}, says="always trusted")
		self.refused("POST", trusted, {"member_id" : NOWHERE}, status=404)
		self.guild.members.remove(self.guild.get_member(MEMBER))
		self.assertEqual(self.ok("DELETE", f"{trusted}/{MEMBER}")["antinuke"]["trusted_ids"], [])

	def test_raid(self) :
		answer = self.ok("PUT", f"{SAFE}/raid", {"enabled" : True, "joins" : 0, "quiet_minutes" : 5, "panic" : True})["raid"]
		self.assertEqual((answer["enabled"], answer["joins"], answer["quiet_minutes"], answer["messages"], answer["panic"]),
		                 (True, 0, 5, 100, True))
		self.refused("PUT", f"{SAFE}/raid", {"join_seconds" : 4}, says="5 to 600")
		self.refused("PUT", f"{SAFE}/raid", {}, says="at least one")
		self.ok("POST", f"{SAFE}/raid/channels", {"channel_id" : CATEGORY})
		self.refused("POST", f"{SAFE}/raid/channels", {"channel_id" : CATEGORY}, says="already")
		self.refused("POST", f"{SAFE}/raid/channels", {"channel_id" : THREAD}, status=404)
		self.assertEqual(self.ok("DELETE", f"{SAFE}/raid/channels/{CATEGORY}")["raid"]["channel_ids"], [])
		self.refused("DELETE", f"{SAFE}/raid/channels/{TEXT}", status=404)
		self.assertGreater(len(Queue().normal_priority_queue), 0, "changes go to the change log")

	def test_the_module_can_only_be_switched_off_by_who_may(self) :
		path, off = f"/modules/{GUILD}", {"SAFETY" : False}
		self.refused("PUT", path, off, user=None, says="user_id")
		self.ok("PUT", f"{SAFE}/antinuke", {"enabled" : True})
		self.refused("PUT", path, off, user=STAFF, status=409, says="only the server owner")
		self.assertTrue(Modules.is_enabled(GUILD, Modules.SAFETY))
		self.ok("PUT", path, off)
		self.assertFalse(Modules.is_enabled(GUILD, Modules.SAFETY))
		with patch.object(ChannelLocks, "why_not_off", return_value="These channels are locked") :
			self.refused("PUT", path, {"UTILITY" : False}, status=409, says="locked")


if __name__ == "__main__" :
	unittest.main()
