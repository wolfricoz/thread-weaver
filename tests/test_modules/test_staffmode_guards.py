"""Tests for the guards on who can approve staff mode (classes/staffmode/ApproverGuards.py, runbook item 17-4).

Someone who just got the approver role can't approve, the owner hears about it, anti-nuke counts it, and the permission
check says who can hand the role out.
"""
import unittest
from datetime import timedelta

import discord

from tests.test_modules import test_staffmode_approvals as base
from classes.permissions.Overrides import bits
from classes.staffmode import ApproverGuards, Checks, Sessions, Settings, Setup
from database.transactions.StaffModeTransactions import StaffModeTransactions
from listeners.MemberRoles import MemberRoles
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_antinuke import NUKER, SECOND
from tests.test_modules.test_permission_access import ADMIN, ADMINS, GUILD, MEMBERS, MOD, MOD_ROLE, OTHER
from tests.test_modules.test_staffmode_settings import APPROVER, APPROVERS


class GuardCase(base.ApprovalCase) :

	async def set_up(self) :
		await super().set_up()
		Setup.set_approver_role(self.owner, self.role_of(APPROVERS))

	def approvers_get(self, user_id, by=ADMIN) :
		"""Someone gets the approver role by hand."""
		before = self.member(user_id)
		self.server.add_member(user_id, {*self.roles(user_id), APPROVERS})
		return self.arrived(before, user_id, by)

	async def arrived(self, before, user_id, by) :
		await MemberRoles(None).on_member_update(before, self.member(user_id))
		await self.happens(self.entry(discord.AuditLogAction.member_role_update, target=user_id, by=by, *[
			{"key" : "$add", "new_value" : [{"id" : str(APPROVERS), "name" : "Approvers"}]}]))

	async def loses(self, user_id) :
		before = self.member(user_id)
		self.server.add_member(user_id, self.roles(user_id) - {APPROVERS})
		await self.settled(MemberRoles(None).on_member_update(before, self.member(user_id)))

	def grant(self, user_id, role_id=APPROVERS) :
		return StaffModeTransactions().grant(GUILD, user_id, role_id)


class TestWaiting(GuardCase) :

	async def test_a_fresh_approver_has_to_wait(self) :
		await self.set_up()
		await self.approvers_get(OTHER)
		await self.start()
		self.assertIn("only just became an approver", await self.clicks(OTHER))
		self.assertFalse(self.elevated())
		self.assertNotIn(OTHER, self.sent)
		StaffModeTransactions().answer(self.session().id, "denied")
		self.later(hours=23, minutes=55)
		await self.start()
		self.assertIn("only just", await self.clicks(OTHER))
		StaffModeTransactions().answer(self.session().id, "denied")
		self.later(hours=24, minutes=1)
		await self.start()
		self.assertIn(OTHER, self.sent)
		self.assertIn("is in staff mode", await self.clicks(OTHER))

	async def test_losing_it_and_getting_it_back_starts_again(self) :
		await self.set_up()
		await self.approvers_get(OTHER)
		first = self.grant(OTHER).got_at
		await self.loses(OTHER)
		self.assertIsNone(self.grant(OTHER))
		self.later(hours=30)
		await self.approvers_get(OTHER)
		self.assertGreater(self.grant(OTHER).got_at, first + timedelta(hours=29))
		await self.start()
		self.assertIn("only just", await self.clicks(OTHER))

	async def test_it_was_given_while_the_bot_was_away(self) :
		await self.set_up()
		self.server.add_member(OTHER, [MEMBERS, APPROVERS])
		self.restart()
		await self.settled(self.staff.check_after_a_start())
		self.assertIsNotNone(self.grant(OTHER))
		self.assertIn(f"<@{OTHER}>", self.alert())

	async def test_without_a_row_nobody_approves(self) :
		"""The click comes before anything else noticed the role."""
		await self.set_up()
		await self.start()
		self.server.add_member(OTHER, [MEMBERS, APPROVERS])
		self.assertIn("only just", await self.clicks(OTHER))
		self.assertIsNotNone(self.grant(OTHER))

	async def test_who_the_owner_names_doesnt_wait(self) :
		await self.set_up()
		await self.approvers_get(OTHER)
		Setup.add_approver(self.owner, self.member(OTHER))
		await self.start()
		self.assertIn("is in staff mode", await self.clicks(OTHER))

	async def test_who_got_on_the_list_past_the_owner_waits(self) :
		await self.set_up()
		self.setting(ConfigMapping.STAFFMODE_APPROVERS, f"{APPROVER},{SECOND}")
		await self.looked()
		self.assertIn("not by you", self.alert())
		await self.start()
		self.assertIn("only just", await self.clicks(SECOND))
		Setup.add_approver(self.owner, self.member(SECOND))
		self.assertIn("is in staff mode", await self.clicks(SECOND))

	async def test_who_had_the_role_already_waits_from_now(self) :
		self.server.add_member(OTHER, [MEMBERS, APPROVERS])
		await self.set_up()
		self.assertIsNotNone(self.grant(OTHER))
		self.alerts.assert_not_called()
		await self.start()
		self.assertIn("only just", await self.clicks(OTHER))

	async def test_another_role_from_the_dashboard(self) :
		await self.set_up()
		self.setting(ConfigMapping.STAFFMODE_APPROVER_ROLE, MOD_ROLE)
		await self.start()
		self.assertIn("only just", await self.clicks(SECOND))
		self.assertIn("your own", await self.clicks(MOD), "a second role changes nothing")

	async def test_a_longer_period_stays_longer(self) :
		await self.set_up()
		self.setting(ConfigMapping.STAFFMODE_WAITING_HOURS, 48)
		await self.looked()
		self.setting(ConfigMapping.STAFFMODE_WAITING_HOURS, 24)
		self.assertEqual(Settings.waiting_hours(GUILD), 48)

	async def test_leaving(self) :
		await self.set_up()
		await self.approvers_get(OTHER)
		self.guild._remove_member(self.member(OTHER))
		bot = base.SimpleNamespace(get_guild=lambda i : self.guild)
		await self.settled(MemberRoles(bot).on_raw_member_remove(
			base.SimpleNamespace(guild_id=GUILD, user=base.SimpleNamespace(id=OTHER))))
		self.assertIsNone(self.grant(OTHER))


class TestNoticing(GuardCase) :

	async def test_the_owner_is_told(self) :
		await self.set_up()
		await self.approvers_get(OTHER)
		self.alerts.assert_called_once()
		self.assertIn(f"got the role <@&{APPROVERS}> from <@{ADMIN}>", self.alert())
		self.assertIn("can approve staff mode from", self.logged())
		await self.looked()
		self.alerts.assert_called_once()

	async def test_anti_nuke_counts_it(self) :
		await self.set_up()
		self.setting(ConfigMapping.ANTINUKE_ENABLED, "ENABLED")
		await self.approvers_get(OTHER, by=NUKER)
		self.assertEqual(self.roles(NUKER), set(), "one grant is the limit")
		self.assertTrue(any("gave out staff permissions" in call.args[1] for call in self.alerts.call_args_list))

	async def test_the_check_names_who_can_hand_it_out(self) :
		await self.set_up()
		self.assertEqual([role.id for role in ApproverGuards.can_hand_out(self.guild)], [ADMINS])
		self.role_of(MOD_ROLE)._permissions = bits("manage_roles")
		found = [check for check in Checks.checks(self.guild) if check.is_issue]
		self.assertEqual({check.role.id for check in found}, {ADMINS, MOD_ROLE})
		self.assertIn("Drag", found[0].text)
		self.assertIn(f"<@&{MOD_ROLE}>", Setup.set_approver_role(self.owner, self.role_of(APPROVERS)))
		self.role_of(APPROVERS).position = 4.5
		self.assertEqual(ApproverGuards.can_hand_out(self.guild), [])
		self.guild._remove_role(APPROVERS)
		self.assertIn("was deleted", next(check.text for check in Checks.checks(self.guild) if check.is_issue))


if __name__ == "__main__" :
	unittest.main()
