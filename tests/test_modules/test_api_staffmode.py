"""Tests for api/staffmode.py (overhaul items 17-1 and 11-3): the owner sets up staff mode on the dashboard."""
import unittest
from unittest.mock import AsyncMock, patch

import discord

from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.staffmode import Protected, Role, Settings, Watch
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.api_helpers import BOT, CATEGORY, GUILD, MEMBER, NOWHERE, OTHER, OTHER_ROLE, OTHER_TEXT, OWNER, \
	ROLE, STAFF, STAFF_ROLE, SetupApiTestCase, SetupApiTests, TEXT, THREAD, member

PATH = f"/staffmode/{GUILD}"
OTHER_MEMBER = 1500


class TestStaffModeRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("staffmode_router",)
	CALLS = [
		("GET", PATH, None), ("PUT", PATH, {"cap" : 3}), ("POST", f"{PATH}/requesters", {"role_id" : str(ROLE)}),
		("DELETE", f"{PATH}/requesters/{ROLE}", None), ("POST", f"{PATH}/approvers", {"member_id" : str(MEMBER)}),
		("DELETE", f"{PATH}/approvers/{MEMBER}", None), ("POST", f"{PATH}/protected", {"channel_id" : str(TEXT)}),
		("DELETE", f"{PATH}/protected/{TEXT}", None)]
	FOREIGN = [
		("PUT", PATH, {"channel_id" : OTHER_TEXT}), ("PUT", PATH, {"approver_role_id" : OTHER_ROLE}),
		("POST", f"{PATH}/requesters", {"role_id" : OTHER_ROLE}), ("DELETE", f"{PATH}/requesters/{OTHER_ROLE}", None),
		("POST", f"{PATH}/approvers", {"member_id" : OTHER_MEMBER}), ("DELETE", f"{PATH}/approvers/{OTHER_MEMBER}", None),
		("POST", f"{PATH}/protected", {"channel_id" : OTHER_TEXT}), ("DELETE", f"{PATH}/protected/{OTHER_TEXT}", None)]

	def setUp(self) :
		super().setUp()
		Settings.reset()
		self.addCleanup(Settings.reset)

	def make_foreign(self) :
		member(self.other, OTHER_MEMBER, discord.Permissions.none(), [])
		for name, body in (("requesters", {"role_id" : OTHER_ROLE}), ("approvers", {"member_id" : OTHER_MEMBER}),
		                   ("protected", {"channel_id" : OTHER_TEXT})) :
			self.ok("POST", f"/staffmode/{OTHER}/{name}", body)

	def foreign_state(self) :
		answer = self.ok("GET", f"/staffmode/{OTHER}")
		self.assertEqual((answer["requester_role_ids"], answer["approver_ids"], answer["protected_ids"]),
		                 ([str(OTHER_ROLE)], [str(OTHER_MEMBER)], [str(OTHER_TEXT)]))
		return answer

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_only_the_owner_sees_or_changes_it(self) :
		before = self.ok("GET", PATH)
		for method, path, body in self.CALLS :
			with self.subTest(f"{method} {path}") :
				self.refused(method, path, body, user=STAFF, status=403, says="Only the server owner")
		self.assertEqual(self.ok("GET", PATH), before)

	def test_the_defaults(self) :
		answer = self.ok("GET", PATH)
		self.assertEqual((answer["enabled"], answer["approval"], answer["waiting_hours"], answer["cap"], answer["cap_minutes"],
		                  answer["max_minutes"], answer["permissions"], answer["strict"]),
		                 (False, True, 24, 2, 10, 60, ["manage_channels"], False))
		self.assertIn("channels", answer["permission_choices"])
		self.assertIn("no Staff mode role", answer["problem"])

	def test_settings(self) :
		answer = self.ok("PUT", PATH, {"channel_id" : str(TEXT), "approver_role_id" : str(STAFF_ROLE), "waiting_hours" : 48,
		                               "approval" : False, "cap" : 5, "cap_minutes" : 30, "max_minutes" : 240,
		                               "permissions" : "channels and permissions"})
		self.assertEqual((answer["channel_id"], answer["approver_role_id"], answer["waiting_hours"], answer["approval"],
		                  answer["cap"], answer["cap_minutes"], answer["max_minutes"], answer["permissions"]),
		                 (str(TEXT), str(STAFF_ROLE), 48, False, 5, 30, 240, ["manage_channels", "manage_roles"]))
		answer = self.ok("PUT", PATH, {"channel_id" : None, "approver_role_id" : None, "cap_minutes" : 20})
		self.assertEqual((answer["channel_id"], answer["approver_role_id"], answer["cap"], answer["cap_minutes"]),
		                 (None, None, 5, 20))

	def test_what_is_refused(self) :
		for body, says in (({}, "at least one"), ({"cap" : None}, "at least one"), ({"cap" : 0}, ""), ({"cap" : 11}, ""),
		                   ({"max_minutes" : 30}, ""), ({"waiting_hours" : 1}, ""), ({"nope" : 1}, ""),
		                   ({"permissions" : "nope"}, ""), ({"enabled" : True}, "Nobody could ask")) :
			with self.subTest(body) :
				self.refused("PUT", PATH, body, says=says)
		self.ok("PUT", PATH, {"waiting_hours" : 48})
		self.refused("PUT", PATH, {"waiting_hours" : 24}, says="only go up")
		self.ok("PUT", PATH, {"waiting_hours" : 48, "cap" : 3})  # a page sends back what it got
		self.refused("PUT", PATH, {"approver_role_id" : GUILD}, says="Pick a role")

	def test_strict_mode_is_premium(self) :
		self.assertTrue(self.ok("PUT", PATH, {"strict" : True})["strict"])
		self.ok("PUT", PATH, {"strict" : False})
		with patch.object(AccessControl(), "premium", []) :
			self.refused("PUT", PATH, {"strict" : True}, says="premium")

	def test_switching_it_on_and_off(self) :
		self.ok("POST", f"{PATH}/requesters", {"role_id" : ROLE})
		ready = AsyncMock(return_value=self.guild.get_role(ROLE))
		with patch.object(Role, "ready", ready), patch.object(Protected, "ensure", AsyncMock()) as ensure :
			self.assertTrue(self.ok("PUT", PATH, {"enabled" : True})["enabled"])
			ready.assert_awaited_once()
			ensure.assert_awaited_once()
		with patch.object(Role, "ready", AsyncMock(side_effect=Settings.StaffModeError("I need **Manage Roles**."))) :
			self.refused("PUT", PATH, {"enabled" : True}, says="I need Manage Roles.")
		with patch.object(Watch, "look", AsyncMock()) as look :
			self.assertFalse(self.ok("PUT", PATH, {"enabled" : False})["enabled"])
			look.assert_awaited_once_with(self.guild)  # ends every session

	def test_requesters(self) :
		self.assertEqual(self.ok("POST", f"{PATH}/requesters", {"role_id" : ROLE})["requester_role_ids"], [str(ROLE)])
		self.refused("POST", f"{PATH}/requesters", {"role_id" : ROLE}, says="already")
		self.refused("POST", f"{PATH}/requesters", {"role_id" : GUILD}, says="everyone")
		self.guild.roles.remove(self.guild.get_role(ROLE))
		self.assertEqual(self.ok("DELETE", f"{PATH}/requesters/{ROLE}")["requester_role_ids"], [])
		self.refused("DELETE", f"{PATH}/requesters/{ROLE}", status=404)

	def test_approvers(self) :
		self.assertEqual(self.ok("POST", f"{PATH}/approvers", {"member_id" : MEMBER})["approver_ids"], [str(MEMBER)])
		self.refused("POST", f"{PATH}/approvers", {"member_id" : OWNER}, says="always approve")
		self.refused("POST", f"{PATH}/approvers", {"member_id" : BOT}, says="bot")
		self.refused("POST", f"{PATH}/approvers", {"member_id" : NOWHERE}, status=404)
		self.guild.members.remove(self.guild.get_member(MEMBER))
		self.assertEqual(self.ok("DELETE", f"{PATH}/approvers/{MEMBER}")["approver_ids"], [])

	def test_protected_channels(self) :
		self.assertEqual(self.ok("POST", f"{PATH}/protected", {"channel_id" : TEXT})["protected_ids"], [str(TEXT)])
		self.refused("POST", f"{PATH}/protected", {"channel_id" : TEXT}, says="already")
		self.refused("POST", f"{PATH}/protected", {"channel_id" : THREAD}, status=404)
		self.refused("DELETE", f"{PATH}/protected/{CATEGORY}", status=404)
		self.assertEqual(self.ok("DELETE", f"{PATH}/protected/{TEXT}")["protected_ids"], [])

	def test_a_value_written_past_the_bot_is_shown_as_it_works(self) :
		ConfigData().add_key(GUILD, ConfigMapping.STAFFMODE_CAP, "0", overwrite=True)
		ConfigData().add_key(GUILD, ConfigMapping.STAFFMODE_APPROVAL, "DISABLED", overwrite=True)
		answer = self.ok("GET", PATH)
		self.assertEqual((answer["cap"], answer["approval"]), (2, True))


if __name__ == "__main__" :
	unittest.main()
