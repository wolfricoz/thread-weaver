"""Tests for api/logging.py, api/settings.py, api/roles.py and api/automation.py (overhaul item 11-3): log channels, what
logs skip, the time zone, role panels, autoresponders and tags from the dashboard."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from classes.automation import Autoresponders, Embeds
from classes.kernel import ServerTime, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.roles import RolePanels
from database.transactions.StaffScopeTransactions import StaffScopeTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.api_helpers import BOT, BOT_ROLE, CATEGORY, FORUM, GUILD, HIGH_ROLE, HUGE, MEMBER, NOWHERE, OTHER, \
	OTHER_FORUM, OTHER_ROLE, OTHER_TEXT, ROLE, STAFF, STAFF_ROLE, SetupApiTestCase, SetupApiTests, TEXT, VOICE, channel, \
	member, role

LOGS, SETTINGS = f"/logging/{GUILD}", f"/settings/{GUILD}"
PANELS, AUTO = f"/roles/{GUILD}/panels", f"/automation/{GUILD}"
OTHER_MEMBER = 1500
PANEL = {"channel_id" : str(TEXT), "title" : "Colours"}
AUTORESPONDER = {"name" : "Hello", "match" : "contains", "pattern" : "hello", "answer" : {"text" : "Hi {user}"}}
TAG = {"name" : "Rules", "answer" : {"text" : "Read the rules"}}


class TestLoggingRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("logging_router", "settings_router")
	CALLS = [
		("GET", LOGS, None), ("PUT", f"{LOGS}/channels/default", {"channel_id" : str(TEXT)}),
		("POST", f"{LOGS}/ignored", {"channel_id" : str(TEXT)}), ("DELETE", f"{LOGS}/ignored/{TEXT}", None),
		("GET", SETTINGS, None), ("PUT", f"{SETTINGS}/timezone", {"timezone" : "Amsterdam"}),
		("POST", f"{SETTINGS}/ignored", {"channel_id" : str(TEXT)}), ("DELETE", f"{SETTINGS}/ignored/{TEXT}", None)]
	FOREIGN = [
		("PUT", f"{LOGS}/channels/default", {"channel_id" : OTHER_TEXT}), ("POST", f"{LOGS}/ignored", {"channel_id" : OTHER_TEXT}),
		("POST", f"{LOGS}/ignored", {"role_id" : OTHER_ROLE}), ("POST", f"{LOGS}/ignored", {"member_id" : OTHER_MEMBER}),
		("DELETE", f"{LOGS}/ignored/{OTHER_TEXT}", None),
		("POST", f"{SETTINGS}/ignored", {"channel_id" : OTHER_FORUM}), ("DELETE", f"{SETTINGS}/ignored/{OTHER_FORUM}", None)]

	def make_foreign(self) :
		member(self.other, OTHER_MEMBER, discord.Permissions.none(), [])
		ConfigData().add_key(OTHER, ConfigMapping.LOG_CHANNEL, OTHER_TEXT)
		ConfigData().add_to_id_list(OTHER, ConfigMapping.LOG_IGNORED_CHANNELS, OTHER_TEXT)
		ConfigData().add_to_id_list(OTHER, ConfigMapping.IGNORED_CHANNELS, OTHER_FORUM)

	def foreign_state(self) :
		answers = self.ok("GET", f"/logging/{OTHER}"), self.ok("GET", f"/settings/{OTHER}")
		self.assertEqual((answers[0]["ignored"]["channel_ids"], answers[1]["ignored_channel_ids"]), ([str(OTHER_TEXT)], [str(OTHER_FORUM)]))
		return answers

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def channels(self) :
		return {found["category"] : (found["channel_id"], found["missing"]) for found in self.ok("GET", LOGS)["channels"]}

	def test_log_channels(self) :
		for name in self.channels() :
			self.ok("PUT", f"{LOGS}/channels/{name}", {"channel_id" : str(TEXT)})
		self.assertEqual(set(self.channels().values()), {(str(TEXT), False)})
		self.assertTrue(ConfigData().get_toggle(GUILD, ConfigMapping.LOG_CHANGES))
		self.ok("PUT", f"{LOGS}/channels/default", {"channel_id" : None})
		self.assertEqual(self.channels()["default"], (None, False))
		self.guild.channels.remove(self.guild.get_channel(TEXT))
		self.assertEqual(self.channels()["messages"], (str(TEXT), True))
		channel(self.guild, discord.TextChannel, 250).permissions_for = lambda who : discord.Permissions(view_channel=True)
		self.refused("PUT", f"{LOGS}/channels/messages", {"channel_id" : 250}, says="in #channel250 to post logs")
		self.refused("PUT", f"{LOGS}/channels/messages", {"channel_id" : VOICE}, status=404)
		self.refused("PUT", f"{LOGS}/channels/nope", {"channel_id" : 250})
		self.refused("PUT", f"{LOGS}/channels/default", {})

	def test_what_logs_skip(self) :
		for body in ({"channel_id" : CATEGORY}, {"role_id" : str(ROLE)}, {"member_id" : MEMBER}, {"member_id" : str(BOT)}) :
			answer = self.ok("POST", f"{LOGS}/ignored", body)
			self.assertIn("now left out", answer["message"])
		self.assertEqual(answer["ignored"], {"channel_ids" : [str(CATEGORY)], "role_ids" : [str(ROLE)], "bot_ids" : [str(BOT)],
		                                     "members"     : 1}, "members are only counted")
		self.assertIn("already", self.ok("POST", f"{LOGS}/ignored", {"role_id" : ROLE})["message"])
		self.guild.members.remove(self.guild.get_member(MEMBER))
		self.assertEqual(self.ok("DELETE", f"{LOGS}/ignored/{MEMBER}")["ignored"]["members"], 0)
		self.refused("DELETE", f"{LOGS}/ignored/{MEMBER}", status=404)
		for body in ({}, {"role_id" : ROLE, "channel_id" : TEXT}, {"role_id" : None}) :
			self.refused("POST", f"{LOGS}/ignored", body, says="one of")
		ConfigData().add_key(GUILD, ConfigMapping.LOG_IGNORED_ROLES, ",".join(str(i) for i in range(1, 91)), overwrite=True)
		self.refused("POST", f"{LOGS}/ignored", {"role_id" : ROLE}, says="full")

	def test_the_time_zone(self) :
		moved = []
		with patch.object(ServerTime, "ON_ZONE_CHANGE", [moved.append]) :
			self.assertEqual(self.ok("PUT", f"{SETTINGS}/timezone", {"timezone" : "amsterdam"})["timezone"], "Europe/Amsterdam")
			self.refused("PUT", f"{SETTINGS}/timezone", {"timezone" : "Atlantis"}, says="don't know")
		self.assertEqual(moved, [GUILD], "what is booked is booked again")
		self.assertIn("Europe/Amsterdam", self.ok("GET", SETTINGS)["timezones"])

	def test_ignored_channels(self) :
		self.assertEqual(self.ok("POST", f"{SETTINGS}/ignored", {"channel_id" : FORUM})["ignored_channel_ids"], [str(FORUM)])
		self.refused("POST", f"{SETTINGS}/ignored", {"channel_id" : FORUM}, says="#channel202 is already ignored")
		self.refused("POST", f"{SETTINGS}/ignored", {"channel_id" : VOICE}, status=404)
		self.guild.channels.remove(self.guild.get_channel(FORUM))
		self.assertEqual(self.ok("DELETE", f"{SETTINGS}/ignored/{FORUM}")["ignored_channel_ids"], [])


class TestRoleRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("roles_router",)
	CALLS = [
		("GET", PANELS, None), ("POST", PANELS, PANEL), ("PUT", f"{PANELS}/1", {"title" : "Pets"}), ("DELETE", f"{PANELS}/1", None),
		("POST", f"{PANELS}/1/post", {}), ("PUT", f"{PANELS}/1/roles/{ROLE}", {}), ("DELETE", f"{PANELS}/1/roles/{ROLE}", None)]
	FOREIGN = [
		("POST", PANELS, PANEL | {"channel_id" : OTHER_TEXT}), ("POST", PANELS, PANEL | {"required_role_id" : OTHER_ROLE}),
		("PUT", f"{PANELS}/1", {"title" : "Mine"}), ("DELETE", f"{PANELS}/1", None), ("POST", f"{PANELS}/1/post", {}),
		("PUT", f"{PANELS}/1/roles/{ROLE}", {}), ("DELETE", f"{PANELS}/1/roles/{OTHER_ROLE}", None),
		("PUT", f"{PANELS}/2", {"required_role_id" : OTHER_ROLE}), ("POST", f"{PANELS}/2/post", {"channel_id" : OTHER_TEXT}),
		("PUT", f"{PANELS}/2/roles/{OTHER_ROLE}", {}), ("DELETE", f"{PANELS}/2/roles/{OTHER_ROLE}", None)]

	def make_foreign(self) :
		made = self.ok("POST", f"/roles/{OTHER}/panels", PANEL | {"channel_id" : OTHER_TEXT})
		self.ok("PUT", f"/roles/{OTHER}/panels/{made['id']}/roles/{OTHER_ROLE}", {})
		self.assertEqual((made["id"], self.panel()), ("1", f"{PANELS}/2"))

	def foreign_state(self) :
		self.assertEqual(self.ok("GET", PANELS)["panels"][0]["title"], "Colours")
		return self.ok("GET", f"/roles/{OTHER}/panels")

	def panel(self, **changes) :
		return f"{PANELS}/{self.ok('POST', PANELS, PANEL | changes)['id']}"

	def setUp(self) :
		super().setUp()
		self.posted = self.guild.get_channel(TEXT)
		self.posted.send = AsyncMock(return_value=SimpleNamespace(id=777, jump_url="https://discord.com/x"))
		self.message = SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())
		self.posted.get_partial_message = lambda message_id : self.message

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_a_panel_from_start_to_end(self) :
		path = self.panel(mode="max", limit=2, style="dropdown", required_role_id=str(STAFF_ROLE))
		self.refused("POST", f"{path}/post", {}, says="Add a role first")
		answer = self.ok("PUT", f"{path}/roles/{ROLE}", {"label" : "Blue", "emoji" : "🔵", "description" : "The sea"})
		self.assertEqual(answer["roles"], [{"role_id"  : str(ROLE), "label" : "Blue", "emoji" : "🔵", "description" : "The sea",
		                                    "position" : 1, "problem" : None}])
		answer = self.ok("POST", f"{path}/post", {})
		self.assertEqual((answer["message_id"], answer["limit"], answer["required_role_id"]), ("777", 2, str(STAFF_ROLE)))
		self.assertEqual(self.posted.send.call_args.kwargs["allowed_mentions"].to_dict(), {"parse" : []})
		answer = self.ok("PUT", path, {"title" : "Pets", "mode" : "normal", "required_role_id" : None})
		self.assertEqual((answer["title"], answer["mode"], answer["limit"], answer["required_role_id"], answer["style"]),
		                 ("Pets", "normal", None, None, "dropdown"))
		self.message.edit.assert_awaited_once()
		self.assertIn("up to date", answer["message"])
		self.guild.roles.remove(self.guild.get_role(ROLE))
		self.assertEqual(self.ok("GET", PANELS)["panels"][0]["roles"][0]["problem"], "this role was deleted")
		self.assertEqual(self.ok("DELETE", f"{path}/roles/{ROLE}")["roles"], [])
		self.ok("DELETE", path)
		self.message.delete.assert_awaited()
		self.assertEqual(self.ok("GET", PANELS)["panels"], [])

	def test_the_rules_for_staff_hold(self) :
		path = self.panel()
		self.refused("PUT", f"{path}/roles/{HIGH_ROLE}", {}, user=STAFF, says="not below your highest role")
		self.refused("PUT", f"{path}/roles/{STAFF_ROLE}", {}, user=STAFF, says="not below your highest role")
		self.ok("PUT", f"{path}/roles/{HIGH_ROLE}", {})
		for method, target, body in (("PUT", path, {"title" : "Mine"}), ("POST", f"{path}/post", {})) :
			self.refused(method, target, body, user=STAFF, says="highest role")
		self.refused("PUT", f"{path}/roles/{BOT_ROLE}", {})
		role(self.guild, 350, 2, discord.Permissions(ban_members=True).value)
		self.refused("PUT", f"{path}/roles/350", {})
		allowed = self.ok("GET", PANELS, user=STAFF)["allowed"]
		self.assertEqual(allowed, [str(ROLE)])

	def test_a_staff_group_with_channels(self) :
		channel(self.guild, discord.TextChannel, 250)
		path = self.panel(channel_id=250)
		StaffScopeTransactions().set_role(GUILD, ROLE, "moderator", commands="roles.panels", channels=str(TEXT))
		StaffScopes.clear_cache()
		self.refused("PUT", path, {"title" : "Mine"}, user=MEMBER, says="You can't change panels in #channel250")
		self.refused("DELETE", path, user=MEMBER, says="can't change panels")
		self.refused("POST", PANELS, PANEL | {"channel_id" : 250}, user=MEMBER, says="can't make panels")
		self.ok("POST", PANELS, PANEL, user=MEMBER)

	def test_refusals(self) :
		path = self.panel()
		for body in ({"title" : ""}, {"title" : " "}, {"title" : "x" * 201}, {"limit" : 3}, {"mode" : "max"}, {"mode" : "nope"},
		             {"limit" : 26, "mode" : "max"}, {"description" : "x" * 2001}, {"channel_id" : None}) :
			self.refused("POST", PANELS, PANEL | body)
		self.refused("POST", PANELS, PANEL | {"channel_id" : FORUM}, status=404)
		self.refused("PUT", path, {}, says="something to change")
		self.refused("PUT", f"{path}/roles/{ROLE}", {"emoji" : "abc"}, says="isn't an emoji")
		self.refused("PUT", f"{path}/roles/{HUGE}", {}, status=404)
		with patch.object(RolePanels, "MAX_PANELS", 1) :
			self.refused("POST", PANELS, PANEL, says="1 role panels")


class TestAutomationRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("automation_router",)
	CALLS = [
		("GET", f"{AUTO}/autoresponders", None), ("POST", f"{AUTO}/autoresponders", AUTORESPONDER),
		("PUT", f"{AUTO}/autoresponders/1", {"enabled" : False}), ("DELETE", f"{AUTO}/autoresponders/1", None),
		("GET", f"{AUTO}/tags", None), ("POST", f"{AUTO}/tags", TAG), ("PUT", f"{AUTO}/tags/1", {"answer" : {"text" : "x"}}),
		("DELETE", f"{AUTO}/tags/1", None)]
	FOREIGN = [
		("PUT", f"{AUTO}/autoresponders/1", {"enabled" : False}), ("DELETE", f"{AUTO}/autoresponders/1", None),
		("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"channel_ids" : [OTHER_TEXT]}),
		("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"role_ids" : [OTHER_ROLE]}),
		("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"answer" : {"embed_id" : 1}}),
		("PUT", f"{AUTO}/tags/1", {"answer" : {"text" : "x"}}), ("DELETE", f"{AUTO}/tags/1", None),
		("POST", f"{AUTO}/tags", TAG | {"answer" : {"embed_id" : 1}})]

	def make_foreign(self) :
		self.assertEqual(Embeds.create(OTHER, "theirs", {"title" : "Theirs"}, created_by=None).id, 1)
		self.ok("POST", f"/automation/{OTHER}/autoresponders", AUTORESPONDER)
		self.ok("POST", f"/automation/{OTHER}/tags", TAG)

	def foreign_state(self) :
		for name in ("autoresponders", "tags") :
			self.assertEqual(self.ok("GET", f"{AUTO}/{name}")[name], [])
		return [self.ok("GET", f"/automation/{OTHER}/{name}") for name in ("autoresponders", "tags")]

	def tearDown(self) :
		Autoresponders.forget(GUILD)
		Autoresponders.forget(OTHER)
		super().tearDown()

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_autoresponders(self) :
		made = self.ok("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"channel_ids" : [str(TEXT), TEXT], "role_ids" : [ROLE],
		                                                                  "cooldown"    : 60, "enabled" : False})
		self.assertEqual({key : made[key] for key in made if key != "id"}, {
			"name"        : "hello", "match" : "contains", "pattern" : "hello", "answer" : {"text" : "Hi {user}", "embed_id" : None},
			"channel_ids" : [str(TEXT)], "role_ids" : [str(ROLE)], "cooldown" : 60, "enabled" : False})
		path = f"{AUTO}/autoresponders/{made['id']}"
		embed = Embeds.create(GUILD, "hi", {"title" : "Hi"}, created_by=None)
		changed = self.ok("PUT", path, {"answer" : {"embed_id" : str(embed.id)}, "enabled" : True, "channel_ids" : []})
		self.assertEqual((changed["answer"], changed["enabled"], changed["channel_ids"], changed["role_ids"]),
		                 ({"text" : None, "embed_id" : str(embed.id)}, True, [], [str(ROLE)]))
		self.assertFalse(self.ok("GET", f"{AUTO}/autoresponders")["autoresponders"][0]["waiting"])
		self.ok("DELETE", path)
		self.refused("DELETE", path, status=404)

	def test_autoresponder_refusals(self) :
		path = f"{AUTO}/autoresponders/{self.ok('POST', f'{AUTO}/autoresponders', AUTORESPONDER)['id']}"
		for body, says in (({}, "already"), ({"name" : "`"}, "backtick"), ({"name" : "b", "pattern" : "(x", "match" : "regex"}, ""),
		                   ({"name" : "b", "pattern" : " "}, ""), ({"name" : "b", "answer" : {}}, "Fill in"),
		                   ({"name" : "b", "answer" : {"text" : "x" * 2001}}, ""), ({"name" : "b", "cooldown" : 4}, ""),
		                   ({"name" : "b", "match" : "nope"}, ""), ({"name" : "b", "channel_ids" : [TEXT] * 26}, "")) :
			self.refused("POST", f"{AUTO}/autoresponders", AUTORESPONDER | body, says=says)
		self.refused("PUT", path, {"answer" : {"text" : " "}}, says="Fill in")
		self.refused("PUT", path, {"channel_ids" : [CATEGORY]}, status=404)
		with patch.object(AccessControl(), "premium", []), patch("api.automation.FREE_LIMIT", 0), \
				patch.object(Autoresponders, "FREE_LIMIT", 1) :
			self.refused("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"name" : "b"}, says="Premium has no limit")
			self.assertTrue(self.ok("GET", f"{AUTO}/autoresponders")["autoresponders"][0]["waiting"])

	def test_a_staff_group_with_channels(self) :
		everywhere = f"{AUTO}/autoresponders/{self.ok('POST', f'{AUTO}/autoresponders', AUTORESPONDER)['id']}"
		StaffScopeTransactions().set_role(GUILD, ROLE, "moderator", commands="autoresponders.manage", channels=str(TEXT))
		StaffScopes.clear_cache()
		says = "doesn't work in all of those channels"
		self.refused("PUT", everywhere, {"enabled" : False}, user=MEMBER, says=says)
		self.refused("DELETE", everywhere, user=MEMBER, says=says)
		self.refused("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"name" : "b"}, user=MEMBER, says=says)
		own = self.ok("POST", f"{AUTO}/autoresponders", AUTORESPONDER | {"name" : "b", "channel_ids" : [TEXT]}, user=MEMBER)["id"]
		self.refused("PUT", f"{AUTO}/autoresponders/{own}", {"channel_ids" : [TEXT, FORUM]}, user=MEMBER, says=says)
		self.refused("PUT", f"{AUTO}/autoresponders/{own}", {"channel_ids" : []}, user=MEMBER, says=says)
		self.ok("PUT", f"{AUTO}/autoresponders/{own}", {"cooldown" : 90}, user=MEMBER)

	def test_tags(self) :
		made = self.ok("POST", f"{AUTO}/tags", TAG)
		self.assertEqual((made["name"], made["answer"]), ("rules", {"text" : "Read the rules", "embed_id" : None}))
		self.refused("POST", f"{AUTO}/tags", TAG, says="already is a tag")
		self.refused("POST", f"{AUTO}/tags", TAG | {"name" : "b", "answer" : {}}, says="Fill in")
		self.refused("POST", f"{AUTO}/tags", TAG | {"name" : "x" * 51})
		path = f"{AUTO}/tags/{made['id']}"
		self.assertEqual(self.ok("PUT", path, {"answer" : {"text" : "New"}})["answer"]["text"], "New")
		self.refused("PUT", path, {"answer" : {"embed_id" : NOWHERE}}, status=404)
		self.assertEqual([tag["name"] for tag in self.ok("GET", f"{AUTO}/tags")["tags"]], ["rules"])
		self.ok("DELETE", path)
		self.assertEqual(self.ok("GET", f"{AUTO}/tags")["tags"], [])


if __name__ == "__main__" :
	unittest.main()
