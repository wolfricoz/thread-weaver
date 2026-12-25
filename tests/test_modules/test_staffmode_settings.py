"""Tests for staff mode's settings and its role (classes/staffmode/Settings.py, Setup.py, Role.py, runbook item 17-1).

Only the owner changes them. A setting that was written straight to the database, as the dashboard does, still has its
limits: the cap is never off, the waiting period never gets shorter, and the role never gets Administrator.
StaffModeCase is the base for the other staff mode tests: the anti-nuke tests' server, with a fake for Discord's role calls.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from tests.test_modules import test_antinuke as base
from classes.boosts import CustomRoles
from classes.kernel import StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.permissions import Roles, Templates
from classes.permissions.Overrides import Override, bits
from classes.safety.Protected import why_not_off
from classes.staffmode import Checks, Role, Settings, Setup
from classes.staffmode.Settings import StaffModeError
from database.transactions.StaffModeTransactions import StaffModeTransactions
from modules.StaffMode import StaffModeCommands
from resources.configs.ConfigMapping import ConfigMapping, staffmode_settings
from tests.test_modules.test_permission_access import (ADMIN, ADMINS, BOT_ROLE, GENERAL, GUILD, MEMBERS, MOD, MOD_ROLE, OTHER,
                                                       OWNER)
from tests.test_modules.test_permission_writer import BOOSTERS, HIGH, http_error

APPROVER, APPROVERS = 70, 25  # a member, and a role
STAFF_ROLE = 90000  # the first role that the bot makes


class StaffModeCase(base.AntiNukeCase) :
	"""A server where Discord also makes, changes, gives and takes roles. Anti-nuke is off."""

	def setUp(self) :
		super().setUp()
		Settings.reset()
		self.addCleanup(Settings.reset)
		ConfigData().remove_key(GUILD, ConfigMapping.ANTINUKE_ENABLED)
		self.staff = StaffModeCommands(SimpleNamespace(guilds=[self.guild], get_guild=lambda i : self.guild))

	def use(self, bot_permissions) :
		super().use(bot_permissions)
		self.guild._add_role(discord.Role(guild=self.guild, state=self.server.state,
		                                  data=self.server.role(APPROVERS, "Approvers", 2, 0)))
		self.server.add_member(APPROVER, [MEMBERS])
		http = self.server.state.http
		http.create_role = AsyncMock(side_effect=self.create_role)
		http.edit_role = AsyncMock(side_effect=self.edit_role)
		http.add_role = AsyncMock(side_effect=self.add_role)
		http.remove_role = AsyncMock(side_effect=self.remove_role)

	async def create_role(self, _guild_id, *, reason=None, name, permissions, **_) :
		data = self.server.role(STAFF_ROLE + self.server.state.http.create_role.call_count - 1, name, 1, permissions)
		self.guild._add_role(discord.Role(guild=self.guild, state=self.server.state, data=data))
		return data

	async def edit_role(self, _guild_id, role_id, *, reason=None, permissions) :
		role = self.guild.get_role(int(role_id))
		role._permissions = int(permissions)
		return self.server.role(role.id, role.name, role.position, permissions)

	async def add_role(self, _guild_id, user_id, role_id, *, reason=None) :
		self.server.add_member(user_id, {*self.roles(user_id), role_id})

	async def remove_role(self, _guild_id, user_id, role_id, *, reason=None) :
		self.server.add_member(user_id, self.roles(user_id) - {role_id})

	def role_of(self, role_id) -> discord.Role :
		return self.guild.get_role(role_id)

	@property
	def owner(self) -> discord.Member :
		return self.member(OWNER)

	async def set_up(self, *requesters) :
		"""Staff mode as an owner sets it up: the Mods role may ask."""
		for role_id in requesters or (MOD_ROLE,) :
			Setup.add_requester(self.owner, self.role_of(role_id))
		await self.settled(Setup.switch(self.owner, True))

	def premium(self) :
		patcher = patch.object(AccessControl(), "premium", [GUILD])
		patcher.start()
		self.addCleanup(patcher.stop)

	def logged(self) -> str :
		return "\n".join(call.args[2].text for call in self.log.call_args_list)

	def staff_command(self, name) :
		return next(c for c in self.staff.walk_app_commands() if c.qualified_name == f"staffmode {name}")

	async def staffmode(self, name, *args, user_id=OWNER, **kwargs) -> str :
		"""Runs a command and returns the last answer."""
		interaction = self.interaction(user_id)
		interaction.command = self.staff_command(name)
		await self.settled(interaction.command.callback(self.staff, interaction, *args, **kwargs))
		return interaction.replies[-1]



class TestSettings(StaffModeCase) :

	def test_defaults(self) :
		self.assertFalse(Settings.is_on(GUILD))
		self.assertTrue(Settings.needs_approval(GUILD))
		self.assertEqual((Settings.cap(GUILD), Settings.window(GUILD).total_seconds()), (2, 600))
		self.assertEqual((Settings.waiting_hours(GUILD), Settings.maximum(GUILD)), (24, 60))
		self.assertEqual(list(Settings.durations(GUILD)), [15, 60])
		self.assertEqual(Settings.permissions(GUILD).value, bits("manage_channels"))

	def test_every_setting_is_in_the_list(self) :
		self.assertEqual({key for key in ConfigMapping if key.name.startswith("STAFFMODE_")}, set(staffmode_settings))

	def test_a_stored_cap_is_never_off_or_too_high(self) :
		for value in ("0", "", "-1", "False", "DISABLED", "11", "9999", "²", "1.5") :
			self.setting(ConfigMapping.STAFFMODE_CAP, value)
			self.assertEqual(Settings.cap(GUILD), 2, value)
		self.setting(ConfigMapping.STAFFMODE_CAP, "1")
		self.assertEqual(Settings.cap(GUILD), 1)
		for value in ("0", "4", "1441") :
			self.setting(ConfigMapping.STAFFMODE_CAP_MINUTES, value)
			self.assertEqual(Settings.window(GUILD).total_seconds(), 600, value)

	def test_a_stored_waiting_period_is_never_shorter(self) :
		for value in ("0", "1", "23", "no") :
			self.setting(ConfigMapping.STAFFMODE_WAITING_HOURS, value)
			self.assertEqual(Settings.waiting_hours(GUILD), 24, value)
		Setup.set_waiting(self.owner, 72)
		self.setting(ConfigMapping.STAFFMODE_WAITING_HOURS, "24")
		self.assertEqual(Settings.waiting_hours(GUILD), 72, "the owner's own 72 hours count")
		with self.assertRaisesRegex(StaffModeError, "only go up") :
			Setup.set_waiting(self.owner, 48)

	def test_stored_permissions_are_never_administrator(self) :
		for names in (("administrator",), ("administrator", "manage_channels"), ("manage_guild", "ban_members", "kick_members")) :
			self.setting(ConfigMapping.STAFFMODE_PERMISSIONS, bits(*names))
			self.assertEqual(Settings.permissions(GUILD).value, bits("manage_channels"), names)

	def test_approval_cant_be_switched_off_in_the_database(self) :
		self.setting(ConfigMapping.STAFFMODE_APPROVAL, "DISABLED")
		self.assertTrue(Settings.needs_approval(GUILD))
		Setup.set_approval(self.owner, False)
		self.assertFalse(Settings.needs_approval(GUILD))
		self.setting(ConfigMapping.STAFFMODE_APPROVAL, "ENABLED")
		self.assertTrue(Settings.needs_approval(GUILD))

	def test_everyone_can_never_ask(self) :
		self.setting(ConfigMapping.STAFFMODE_REQUESTERS, f"{GUILD},{MOD_ROLE}")
		self.assertEqual(Settings.requesters(GUILD), {MOD_ROLE})

	def test_other_numbers(self) :
		self.setting(ConfigMapping.STAFFMODE_MAX_MINUTES, "100000")
		self.assertEqual(Settings.maximum(GUILD), 60)
		with self.assertRaisesRegex(StaffModeError, "can't be switched off") :
			Setup.set_cap(self.owner, 0)
		with self.assertRaises(StaffModeError) :
			Setup.set_cap(self.owner, 2, 1)
		self.assertIn("**5** channels", Setup.set_cap(self.owner, 5, 60))
		Setup.set_maximum(self.owner, 240)
		self.assertEqual(list(Settings.durations(GUILD)), [15, 60, 240])


class TestOwnerOnly(StaffModeCase) :

	async def test_nobody_else_changes_anything(self) :
		role, member = self.role_of(MOD_ROLE), self.member(APPROVER)
		for by in (self.member(ADMIN), self.member(MOD)) :
			for change in (lambda : Setup.add_requester(by, role), lambda : Setup.remove_requester(by, MOD_ROLE),
			               lambda : Setup.set_channel(by, None), lambda : Setup.set_approval(by, False),
			               lambda : Setup.add_approver(by, member), lambda : Setup.remove_approver(by, APPROVER),
			               lambda : Setup.set_approver_role(by, role), lambda : Setup.set_waiting(by, 48),
			               lambda : Setup.set_cap(by, 5), lambda : Setup.set_maximum(by, 240)) :
				with self.assertRaisesRegex(StaffModeError, "Only the server owner") :
					change()
			for change in (Setup.set_up(by, role), Setup.switch(by, True), Setup.set_permissions(by, "channels"),
			               Setup.set_strict(by, True)) :
				with self.assertRaisesRegex(StaffModeError, "Only the server owner") :
					await change
		self.assertFalse(set(ConfigData().get_guild(GUILD)) & {str(key) for key in staffmode_settings})
		self.server.state.http.create_role.assert_not_called()

	async def test_the_commands_refuse_others(self) :
		for name, args in (("setup", [self.role_of(MOD_ROLE)]), ("switch", [SimpleNamespace(value="on")]),
		                   ("permissions", ["channels"]), ("cap", [3])) :
			self.assertIn("Only the server owner", await self.staffmode(name, *args, user_id=ADMIN))
		self.assertIn("can see this", await self.staffmode("status", user_id=OTHER))

	async def test_only_the_owner_switches_the_module_off(self) :
		await self.set_up()
		self.assertIn("Staff mode", why_not_off(self.member(ADMIN)))
		self.assertIsNone(why_not_off(self.owner))


class TestApprovers(StaffModeCase) :

	def test_the_list(self) :
		self.assertIn("can now approve", Setup.add_approver(self.owner, self.member(APPROVER)))
		self.assertEqual(Settings.approvers(GUILD), {APPROVER})
		self.assertIsNone(StaffModeTransactions().grant(GUILD, APPROVER, Settings.NAMED).got_at)
		self.assertIn("put <@70> on the list", self.logged())
		with self.assertRaises(StaffModeError) :
			Setup.add_approver(self.owner, self.owner)
		self.assertIn("no longer", Setup.remove_approver(self.owner, APPROVER))
		self.assertEqual((Settings.approvers(GUILD), StaffModeTransactions().grants(GUILD)), (set(), []))
		self.assertIn("off the list", self.logged())

	def test_a_full_list(self) :
		ConfigData().set_id_list(GUILD, ConfigMapping.STAFFMODE_APPROVERS, set(range(1000, 1010)))
		with self.assertRaisesRegex(StaffModeError, "10 approvers") :
			Setup.add_approver(self.owner, self.member(APPROVER))

	def test_the_role(self) :
		for role_id in (GUILD, BOOSTERS) :
			with self.assertRaises(StaffModeError) :
				Setup.set_approver_role(self.owner, self.role_of(role_id))
		self.assertIn("24 hours", Setup.set_approver_role(self.owner, self.role_of(APPROVERS)))
		self.assertEqual(Settings.approver_role(GUILD), APPROVERS)
		self.assertIn("the approver role", self.logged())
		Setup.set_approver_role(self.owner, None)
		self.assertIsNone(Settings.approver_role(GUILD))


class TestTheRole(StaffModeCase) :

	async def test_setup_makes_one_role(self) :
		text = await self.staffmode("setup", self.role_of(MOD_ROLE), self.server.channel(GENERAL))
		self.assertIn("Staff mode is on", text)
		role = Role.role(self.guild)
		self.assertEqual((role.name, role.permissions.value), ("Staff mode", bits("manage_channels")))
		self.assertLess(role, self.guild.me.top_role)
		self.assertTrue(Settings.is_on(GUILD))
		self.assertEqual(Settings.channel(self.guild).id, GENERAL)
		await self.staffmode("setup", self.role_of(MOD_ROLE))
		self.assertEqual(self.server.state.http.create_role.await_count, 1)

	async def test_what_the_bot_cant_give(self) :
		Setup.add_requester(self.owner, self.role_of(MOD_ROLE))
		text = await self.staffmode("permissions", "channels, permissions and webhooks")
		self.assertIn("Manage Webhooks", text)
		self.assertIn("needs **Manage Webhooks**", await self.staffmode("switch", SimpleNamespace(value="on")))
		self.assertFalse(Settings.is_on(GUILD))
		self.server.state.http.create_role.assert_not_called()

	async def test_a_failing_discord(self) :
		Setup.add_requester(self.owner, self.role_of(MOD_ROLE))
		self.server.state.http.create_role = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		with self.assertLogs(level="WARNING") :
			self.assertIn("didn't let me make", await self.staffmode("switch", SimpleNamespace(value="on")))
		self.assertFalse(Settings.is_on(GUILD))

	async def test_nobody_can_ask_yet(self) :
		self.assertIn("Nobody could ask", await self.staffmode("switch", SimpleNamespace(value="on")))

	async def test_a_changed_role_is_put_back(self) :
		await self.set_up()
		role = Role.role(self.guild)
		role._permissions = bits("administrator")
		self.assertTrue(await self.settled(Role.keep(self.guild)))
		self.assertEqual(role.permissions.value, bits("manage_channels"))

	async def test_a_template_of_the_server(self) :
		await self.set_up()
		everyone, mods = Templates.Entry(Templates.EVERYONE), Templates.Entry(Templates.ONE_ROLE, MOD_ROLE)
		with patch.object(Templates, "custom", return_value=[
			Templates.Template(1, "Helpers", {everyone : Override(deny=bits("send_messages")),
			                                  mods : Override(allow=bits("manage_channels", "view_channel"))}),
			Templates.Template(2, "Bad", {mods : Override(allow=bits("administrator", "manage_channels"))}),
			Templates.Template(3, "Empty", {everyone : Override(deny=bits("send_messages"))})]) :
			self.assertIn("Bad", Setup.templates(GUILD))
			await self.staffmode("permissions", "Helpers")
			self.assertEqual(Role.role(self.guild).permissions.value, bits("manage_channels", "view_channel"))
			self.assertIn("Administrator", await self.staffmode("permissions", "Bad"))
			self.assertIn("allows nothing", await self.staffmode("permissions", "Empty"))
			self.assertIn("no template", await self.staffmode("permissions", "Nothing"))
		self.assertEqual(Role.role(self.guild).permissions.value, bits("manage_channels", "view_channel"))

	async def test_strict_mode_leaves_out_managing_channels(self) :
		with self.assertRaisesRegex(StaffModeError, "premium") :
			await Setup.set_strict(self.owner, True)
		self.premium()
		self.setting(ConfigMapping.STAFFMODE_PERMISSIONS, bits("manage_channels", "manage_roles", "manage_messages"))
		await Setup.set_strict(self.owner, True)
		self.assertEqual(Settings.permissions(GUILD).value, bits("manage_messages"))
		AccessControl().premium.clear()
		self.assertEqual(Settings.permissions(GUILD).value, bits("manage_messages"), "nobody gets more when premium ends")
		self.assertFalse(Settings.strict(GUILD))

	async def test_the_permission_check(self) :
		self.assertEqual(list(Checks.checks(self.guild)), [])
		await self.set_up()
		self.assertFalse([check.text for check in Checks.checks(self.guild) if check.is_issue])
		role = Role.role(self.guild)
		role.position = 20
		self.assertIn("not below", next(check.text for check in Checks.checks(self.guild) if check.is_issue))
		role.position = 1
		self.setting(ConfigMapping.STAFFMODE_PERMISSIONS, bits("mention_everyone"))
		self.assertIn("I can only give permissions", next(c.text for c in Checks.checks(self.guild) if c.is_issue))
		self.guild._remove_role(role.id)
		self.assertIn("someone deleted it", next(check.text for check in Checks.checks(self.guild) if check.is_issue))


class TestOtherFeatures(StaffModeCase) :
	"""The Staff mode role and the approver role can't be handed out by anything else."""

	async def test_no_other_feature_gives_these_roles(self) :
		await self.set_up()
		role, approvers = Role.role(self.guild), self.role_of(APPROVERS)
		role._permissions = 0
		self.assertIsNone(Roles.automatic_role_problem(approvers))
		Setup.set_approver_role(self.owner, approvers)
		for found in (role, approvers) :
			for problem in (Roles.role_problem, Roles.automatic_role_problem) :
				self.assertIn("can't be handed out automatically", problem(found))
		with self.assertRaisesRegex(StaffScopes.StaffGroupError, "Staff mode role") :
			StaffScopes.set_role(self.owner, StaffScopes.MODERATOR, role)
		for found in (GUILD, BOOSTERS, role.id) :
			with self.assertRaises(StaffModeError) :
				Setup.add_requester(self.owner, self.role_of(found))

	async def test_boosters_cant_copy_the_name(self) :
		await self.set_up()
		for name in ("Staff mode", "STAFF  MODE", "the staff mode team") :
			with self.assertRaises(CustomRoles.Refused) :
				CustomRoles.clean_name(self.guild, name)


if __name__ == "__main__" :
	unittest.main()
