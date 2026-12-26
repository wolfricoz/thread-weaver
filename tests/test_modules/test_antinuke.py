"""Tests for anti-nuke (classes/safety/AntiNuke.py, listeners/AuditLogListener.py, /antinuke, overhaul item 03-8).

Each watched action trips at its limit, trusted people never do, roles are saved before they are taken, and staff can put
them back. In doubt it only alerts. The server and the audit log entries are made of real discord.py objects.
"""
import asyncio
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import AuditLogAction
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.moderation.Cases import CaseRefused
from classes.permissions.Overrides import bits
from classes.safety import AntiNuke
from classes.safety.AntiNuke import AntiNukeError, LIMIT_KEYS, RESPONSE_KEYS, Response, Threat
from classes.safety.Protected import why_not_off
from classes.support import RetentionPolicy
from data.enums.Cases import CaseSource, CaseType
from database.database import AntiNukeQuarantine
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from listeners import AuditLogListener as listener
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_panic as base
from tests.test_modules.test_permission_access import ADMIN, ADMINS, BOT_ROLE, GUILD, MEMBERS, MOD, MOD_ROLE, OTHER, OWNER
from tests.test_modules.test_permission_writer import BOOSTERS, BOT, HIGH, http_error
from views.moderation.QuarantineAlert import RestoreButton, _restore, quarantine_view

NUKER, SECOND = 60, 61
DOWN = OperationalError("SELECT", {}, Exception("down"))
DELETES = [AuditLogAction.channel_delete] * 3


class AntiNukeCase(base.SafetyCase) :
	"""A server with anti-nuke on, and a member with a staff role to misuse."""

	def setUp(self) :
		super().setUp()
		AntiNuke.reset()
		self.addCleanup(AntiNuke.reset)
		self.setting(ConfigMapping.ANTINUKE_ENABLED, "ENABLED")

	def use(self, bot_permissions) :
		super().use(bot_permissions | bits("view_audit_log", "kick_members"))
		self.server.add_member(NUKER, [MOD_ROLE, ADMINS, MEMBERS])
		self.server.add_member(SECOND, [MOD_ROLE])
		self.edits = []
		self.server.state.http.edit_member = AsyncMock(side_effect=self.edit_member)
		self.server.state.http.remove_role = AsyncMock(side_effect=http_error(403, discord.Forbidden))

	def setting(self, key, value) :
		ConfigData().add_key(GUILD, key, str(value), overwrite=True)

	async def edit_member(self, _guild_id, user_id, *, reason=None, roles) :
		"""Discord's side of member.edit(roles=)."""
		self.edits.append((user_id, reason))
		self.server.add_member(user_id, [int(role) for role in roles])
		return {"user" : {"id" : user_id, "username" : "x", "discriminator" : "0", "avatar" : None},
		        "roles" : list(roles), "joined_at" : None, "deaf" : False, "mute" : False, "flags" : 0}

	def roles(self, user_id=NUKER) -> set[int] :
		return {role.id for role in self.member(user_id).roles if not role.is_default()}

	def entry(self, action, *changes, target=777, by=NUKER, options=None) -> discord.AuditLogEntry :
		data = {"id" : "1", "action_type" : action.value, "target_id" : str(target), "user_id" : by and str(by),
		        "reason" : None, "changes" : list(changes)}
		if options :
			data["options"] = options
		return discord.AuditLogEntry(users={}, integrations={}, app_commands={}, automod_rules={}, webhooks={},
		                             guild=self.guild, data=data)

	async def happens(self, *actions, **options) :
		"""These entries arrive, and what they set off is done."""
		for action in actions :
			entry = action if isinstance(action, discord.AuditLogEntry) else self.entry(action, **options)
			await listener.AuditLogListener(None).on_audit_log_entry_create(entry)
		await self.settled(asyncio.sleep(0))

	def alert(self) -> str :
		return self.alerts.call_args.args[1]

	def quarantined(self, user_id=NUKER) -> str | None :
		row = AntiNukeTransactions().quarantined(GUILD, user_id)
		return row and row.roles


class TestLimits(AntiNukeCase) :

	async def test_each_action_trips_at_its_limit(self) :
		prune = {"delete_member_days" : "7", "members_removed" : "40"}
		for action, limit, options in (
				(AuditLogAction.channel_delete, 3, None), (AuditLogAction.role_delete, 3, None), (AuditLogAction.kick, 5, None),
				(AuditLogAction.ban, 5, None), (AuditLogAction.webhook_create, 5, None),
				(AuditLogAction.member_prune, 1, prune), (AuditLogAction.bot_add, 1, None)) :
			with self.subTest(action=action.name) :
				self.server.add_member(NUKER, [MOD_ROLE])
				self.alerts.reset_mock()
				await self.happens(*[action] * (limit - 1), options=options)
				self.alerts.assert_not_called()
				self.assertEqual(self.roles(), {MOD_ROLE})
				await self.happens(action, options=options)
				self.alerts.assert_called_once()
				self.assertEqual(self.roles(), set())

	async def test_other_actions_and_other_people_do_not_count(self) :
		await self.happens(*[AuditLogAction.channel_create, AuditLogAction.unban, AuditLogAction.webhook_delete] * 10)
		await self.happens(*DELETES[:2])
		await self.happens(*DELETES[:2], by=SECOND)
		await self.happens(AuditLogAction.role_delete, AuditLogAction.role_delete)
		self.alerts.assert_not_called()

	async def test_old_ones_stop_counting(self) :
		await self.happens(*DELETES[:2])
		with patch.object(AntiNuke.time, "monotonic", return_value=time.monotonic() + AntiNuke.WINDOW + 1) :
			await self.happens(*DELETES[:2])
			self.alerts.assert_not_called()
			await self.happens(DELETES[0])
			self.alerts.assert_called_once()

	async def test_limits_can_change(self) :
		self.setting(LIMIT_KEYS[Threat.CHANNEL_DELETE], 1)
		self.setting(LIMIT_KEYS[Threat.BAN], 0)
		await self.happens(*[AuditLogAction.ban] * 20)
		self.alerts.assert_not_called()
		await self.happens(DELETES[0])
		self.assertEqual(self.roles(), set())

	async def test_off_by_default_and_with_the_module(self) :
		ConfigData().remove_key(GUILD, ConfigMapping.ANTINUKE_ENABLED)
		await self.happens(*DELETES * 3)
		self.setting(ConfigMapping.ANTINUKE_ENABLED, "ENABLED")
		self.setting(base.Modules.get(base.Modules.SAFETY).key, "DISABLED")
		await self.happens(*DELETES * 3)
		self.alerts.assert_not_called()

	async def test_nothing_is_kept_forever(self) :
		with patch.object(AntiNuke, "MANY", 3) :
			for user_id in range(10) :
				AntiNuke.saw(self.guild, 5000 + user_id, Threat.KICK)
			later = time.monotonic() + AntiNuke.WINDOW + 1
			with patch.object(AntiNuke.time, "monotonic", return_value=later) :
				AntiNuke.saw(self.guild, 1, Threat.BAN)
				AntiNuke.saw(self.guild, OTHER, Threat.KICK)
		self.assertEqual(len(AntiNuke._seen), 1)


class TestGrants(AntiNukeCase) :

	def permissions(self, action, before, after, **options) :
		return self.entry(action, {"key" : "permissions", "old_value" : str(before), "new_value" : str(after)}, **options)

	def given(self, role_id, **options) :
		return self.entry(AuditLogAction.member_role_update,
		                  {"key" : "$add", "new_value" : [{"id" : str(role_id), "name" : "x"}]}, **options)

	async def test_a_role_gets_staff_permissions(self) :
		await self.happens(self.permissions(AuditLogAction.role_update, bits("send_messages"), bits("ban_members"),
		                                    target=MEMBERS))
		self.assertIn(f"They gave <@&{MEMBERS}> **Ban Members**", self.alert())
		self.assertEqual(self.roles(), set())

	async def test_a_new_role_with_staff_permissions(self) :
		await self.happens(self.entry(AuditLogAction.role_create, {"key" : "permissions", "new_value" : "8"}, target=70))
		self.assertIn("**Administrator**", self.alert())

	async def test_a_member_gets_a_staff_role(self) :
		await self.happens(self.given(ADMINS, target=OTHER))
		self.assertIn(f"They gave <@{OTHER}> **Admins**", self.alert())

	async def test_harmless_changes(self) :
		update = AuditLogAction.role_update
		await self.happens(
			self.given(MEMBERS, target=OTHER), self.given(424242, target=OTHER), self.given(ADMINS, target=BOT),
			self.permissions(update, 8, bits("send_messages"), target=MEMBERS),
			self.permissions(update, bits("ban_members"), bits("ban_members", "send_messages"), target=MEMBERS),
			self.entry(update, {"key" : "name", "old_value" : "a", "new_value" : "b"}, target=MEMBERS),
			self.entry(AuditLogAction.member_role_update,
			           {"key" : "$remove", "new_value" : [{"id" : str(ADMINS), "name" : "x"}]}, target=OTHER))
		self.alerts.assert_not_called()


class TestWhoIsLeftAlone(AntiNukeCase) :

	async def test_the_owner_the_bot_and_nobody(self) :
		for user_id in (OWNER, BOT, None) :
			await self.happens(*DELETES * 3, by=user_id)
		await self.settled(AntiNuke.respond(self.guild, OWNER, Threat.KICK, 5), AntiNuke.respond(self.guild, BOT, Threat.KICK, 5))
		self.alerts.assert_not_called()
		self.assertEqual(self.edits, [])

	async def test_trusted(self) :
		AntiNuke.trust(self.member(OWNER), self.member(NUKER))
		await self.happens(*DELETES * 3)
		self.alerts.assert_not_called()
		AntiNuke.untrust(self.member(OWNER), NUKER)
		await self.happens(*DELETES)
		self.assertEqual(self.roles(), set())

	async def test_an_unreadable_trusted_list_only_alerts(self) :
		with patch.object(AntiNukeTransactions, "is_trusted", side_effect=DOWN), self.assertLogs(level="ERROR") :
			await self.happens(*DELETES)
		self.assertIn("I did nothing", self.alert())
		self.assertEqual((self.edits, self.quarantined()), ([], None))

	async def test_only_the_owner_changes_the_list(self) :
		for change in (lambda : AntiNuke.trust(self.member(ADMIN), self.member(ADMIN)),
		               lambda : AntiNuke.untrust(self.member(ADMIN), NUKER),
		               lambda : AntiNuke.trust(self.member(OWNER), self.member(OWNER)),
		               lambda : AntiNuke.untrust(self.member(OWNER), NUKER)) :
			self.assertRaises(AntiNukeError, change)
		self.log.assert_not_called()
		AntiNuke.trust(self.member(OWNER), self.member(NUKER))
		self.assertRaises(AntiNukeError, AntiNuke.trust, self.member(OWNER), self.member(NUKER))
		self.assertIn("trusted list", self.log.call_args.args[2].text)


class TestResponses(AntiNukeCase) :

	async def test_roles_are_saved_and_taken(self) :
		await self.happens(*DELETES)
		self.assertEqual((self.roles(), set(self.quarantined().split(","))),
		                 (set(), {str(MOD_ROLE), str(ADMINS), str(MEMBERS)}))
		self.assertEqual(len(self.edits), 1, "one call, not one per role")
		self.assertIn("anti-nuke", self.edits[0][1])
		self.assertIn("deleted 3 channel(s)", self.alert())
		self.assertIn("**Admins**", self.alert())
		self.assertIsNotNone(self.alerts.call_args.args[2])
		self.assertIn("Anti-nuke", self.log.call_args.args[2].text)

	async def test_through_the_fastlane(self) :
		with patch.object(Queue(), "add", side_effect=AssertionError("not through the queue")) :
			await self.happens(*DELETES)
		self.assertEqual(self.roles(), set())

	async def test_roles_the_bot_cannot_take(self) :
		self.server.add_member(NUKER, [MOD_ROLE, HIGH, BOOSTERS])
		self.guild.get_role(HIGH)._permissions = 8
		await self.happens(*DELETES)
		self.assertEqual(self.roles(), {HIGH, BOOSTERS})
		self.assertIn("Act now", self.alert())
		self.assertIn("**High**", self.alert())
		self.assertNotIn(str(HIGH), self.quarantined().split(","))
		self.assertEqual(AntiNuke.out_of_reach(self.guild), [self.guild.get_role(HIGH)])

	async def test_nothing_is_taken_that_cannot_be_saved(self) :
		with patch.object(AntiNukeTransactions, "quarantine", side_effect=DOWN), self.assertLogs(level="ERROR") :
			await self.happens(*DELETES)
		self.assertEqual((self.edits, len(self.roles())), ([], 3))
		self.assertIn("so I took none", self.alert())
		self.assertIn("Act now", self.alert())

	async def test_when_discord_refuses(self) :
		self.server.state.http.edit_member.side_effect = http_error(403, discord.Forbidden)
		with self.assertLogs(level="WARNING") :
			await self.happens(*DELETES)
		self.assertEqual(self.server.state.http.remove_role.call_count, 3, "then one by one")
		self.assertIn("Act now", self.alert())
		self.assertNotIn("I took their roles", self.alert())

	async def test_alert_only(self) :
		self.setting(RESPONSE_KEYS[Threat.CHANNEL_DELETE], "ALERT")
		await self.happens(*DELETES * 3)
		self.assertEqual((self.edits, self.quarantined()), ([], None))
		self.alerts.assert_called_once()

	async def test_kick_is_a_case(self) :
		self.setting(RESPONSE_KEYS[Threat.CHANNEL_DELETE], "KICK")
		opened = AsyncMock(return_value=SimpleNamespace(case=SimpleNamespace(number=8)))
		with patch.object(AntiNuke, "open_case", opened) :
			await self.happens(*DELETES)
		self.assertEqual((opened.call_args.args[1], opened.call_args.kwargs["source"]), (CaseType.KICK, CaseSource.SAFETY))
		self.assertIn("case #8", self.alert())
		self.assertEqual(self.roles(), set())
		self.server.add_member(NUKER, [MOD_ROLE])
		with patch.object(AntiNuke, "open_case", AsyncMock(side_effect=CaseRefused("No."))) :
			await self.happens(*DELETES)
		self.assertIn("couldn't kick them: No.", self.alert())

	async def test_panic(self) :
		self.setting(RESPONSE_KEYS[Threat.CHANNEL_DELETE], "PANIC")
		await self.happens(*DELETES)
		self.assertEqual(self.roles(), set())
		self.assert_locked(*base.CHANNELS)
		self.assertEqual(base.Panic.state(GUILD).cause, base.Lockdown.ANTI_NUKE)

	async def test_someone_who_left(self) :
		self.guild._remove_member(self.member(NUKER))
		self.server.state.http.get_member = AsyncMock(side_effect=http_error(404, discord.NotFound))
		await self.happens(*DELETES)
		self.assertIn("aren't in the server anymore", self.alert())

	async def test_twice_keeps_every_role(self) :
		await self.happens(*DELETES)
		self.server.add_member(NUKER, [MOD_ROLE])
		await self.happens(*[AuditLogAction.role_delete] * 3)
		self.assertEqual(set(self.quarantined().split(",")), {str(MOD_ROLE), str(ADMINS), str(MEMBERS)})
		self.assertEqual(self.rows(AntiNukeQuarantine), 1)

	async def test_kicks_with_this_bot_count_too(self) :
		for _ in range(5) :
			AntiNuke.kicked_by_command(self.guild, NUKER)
		await self.settled(asyncio.sleep(0))
		self.assertEqual(self.roles(), set())


class TestRestore(AntiNukeCase) :

	async def asyncSetUp(self) :
		await self.happens(*DELETES)

	async def test_everything_is_back(self) :
		text = await AntiNuke.restore(self.guild, NUKER, self.member(OWNER))
		self.assertEqual((self.roles(), self.quarantined()), ({MOD_ROLE, ADMINS, MEMBERS}, None))
		self.assertIn("**Admins**", text)
		self.assertIn("undid", self.log.call_args.args[2].text)
		with self.assertRaises(AntiNukeError) :
			await AntiNuke.restore(self.guild, NUKER, self.member(OWNER))

	async def test_who_may(self) :
		self.server.add_member(SECOND, [MOD_ROLE])
		for user_id, why in ((NUKER, "Someone else"), (SECOND, "the server owner has to"), (ADMIN, "the server owner has to")) :
			with self.subTest(user=user_id), self.assertRaisesRegex(AntiNukeError, why) :
				await AntiNuke.restore(self.guild, NUKER, self.member(user_id))
		self.assertEqual(self.roles(), set())

	async def test_what_cannot_be_given_stays_saved(self) :
		self.guild.get_role(MOD_ROLE).position = 20
		self.guild._remove_role(MEMBERS)
		text = await AntiNuke.restore(self.guild, NUKER, self.member(OWNER))
		self.assertEqual((self.roles(), self.quarantined()), ({ADMINS}, str(MOD_ROLE)))
		self.assertIn("couldn't give **Mods**", text)
		self.assertIn("1 role(s) no longer exist", text)

	async def test_a_failure_keeps_them_saved(self) :
		self.server.state.http.edit_member.side_effect = http_error(500)
		with self.assertRaises(AntiNukeError), self.assertLogs(level="WARNING") :
			await AntiNuke.restore(self.guild, NUKER, self.member(OWNER))
		self.assertEqual(len(self.quarantined().split(",")), 3)

	async def test_after_90_days_they_cant_be_given_back(self) :
		purge = next(p for p in RetentionPolicy.registered() if p.name == "roles taken by anti-nuke")
		row_id = AntiNukeTransactions().quarantined(GUILD, NUKER).id

		def taken(**ago) -> None :
			with AntiNukeTransactions().createsession() as session, session.begin() :
				session.execute(update(AntiNukeQuarantine).values(created_at=datetime.now(timezone.utc) - timedelta(**ago)))

		taken(days=89, hours=23)
		self.assertEqual((purge.run(purge.days), len(self.quarantined().split(","))), (0, 3))
		taken(days=90, minutes=5)
		self.assertEqual((purge.run(purge.days), self.quarantined()), (1, None))
		click = SimpleNamespace(user=SimpleNamespace(id=OWNER), channel=None, client=SimpleNamespace(get_guild=lambda i : self.guild))
		for attempt in (AntiNuke.restore(self.guild, NUKER, self.member(OWNER)), _restore(click, row_id)) :
			with self.assertRaisesRegex(AntiNukeError, "more than 90 days ago.*by hand") :
				await attempt
		self.assertEqual(self.roles(), set())

	async def test_the_button(self) :
		row_id = AntiNukeTransactions().quarantined(GUILD, NUKER).id
		button = quarantine_view(row_id).children[0]
		match = RestoreButton.__discord_ui_compiled_template__.fullmatch(button.custom_id)
		again = await RestoreButton.from_custom_id(None, None, match)
		self.assertEqual(again.row_id, row_id)

		def click(user_id) :
			"""From the owner's DMs: no guild on the interaction."""
			return SimpleNamespace(user=SimpleNamespace(id=user_id), channel=None,
			                       client=SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None))

		for user_id in (OTHER, MOD, 123456) :
			with self.subTest(user=user_id), self.assertRaisesRegex(AntiNukeError, "Ask the server owner") :
				await _restore(click(user_id), row_id)
		await _restore(click(OWNER), row_id)
		self.assertEqual(self.roles(), {MOD_ROLE, ADMINS, MEMBERS})
		with self.assertRaisesRegex(AntiNukeError, "already") :
			await _restore(click(OWNER), row_id)


class TestCommands(AntiNukeCase) :

	def command(self, name) :
		return next(c for c in self.cog.walk_app_commands() if c.qualified_name == name)

	async def test_only_the_owner_changes_it(self) :
		threat, on = SimpleNamespace(value="kick", name="Kicks"), SimpleNamespace(value="on")
		for name, args in (("switch", (on,)), ("limit", (threat, 2)), ("trust", (self.member(OTHER),)),
		                   ("untrust", (self.member(OTHER),)), ("response", (threat, SimpleNamespace(value="alert")))) :
			with self.subTest(command=name) :
				interaction = await self.run_command(f"antinuke {name}", *args)
				self.assertIn("Only the server owner", interaction.replies[0])
		self.assertEqual((AntiNuke.limit_of(GUILD, Threat.KICK), AntiNuke.trusted(GUILD)), (5, []))

	async def test_the_owner_changes_it(self) :
		threat = SimpleNamespace(value="kick", name="Kicks")
		await self.run_command("antinuke limit", threat, user_id=OWNER, number=1)
		await self.run_command("antinuke response", threat, SimpleNamespace(value="alert"), user_id=OWNER)
		await self.run_command("antinuke trust", self.member(OTHER), user_id=OWNER)
		self.assertEqual((AntiNuke.limit_of(GUILD, Threat.KICK), AntiNuke.response_to(GUILD, Threat.KICK),
		                  AntiNuke.trusted(GUILD)), (1, Response.ALERT, [OTHER]))
		text = (await self.run_command("antinuke status", user_id=OWNER)).replies[0]
		self.assertIn("Members kicked: at 1: only tell staff", text)
		self.assertIn(f"<@{OTHER}>", text)
		await self.run_command("antinuke switch", SimpleNamespace(value="off"), user_id=OWNER)
		self.assertFalse(AntiNuke.is_on(GUILD))

	async def test_switching_it_on_lists_the_roles_that_can_do_damage(self) :
		text = (await self.run_command("antinuke switch", SimpleNamespace(value="on"), user_id=OWNER)).replies[0]
		count = len(self.guild.get_role(ADMINS).members)
		self.assertIn(f"<@&{ADMINS}>: Administrator ({count} member{'' if count == 1 else 's'})", text)

	async def test_status_shows_what_it_cannot_do(self) :
		self.guild.get_role(HIGH)._permissions = 8
		self.server.add_member(OTHER, [HIGH])
		self.server.add_member(SECOND, [ADMINS])
		self.member(SECOND)._user.bot = True
		self.guild.get_role(BOT_ROLE)._permissions &= ~bits("view_audit_log")
		text = (await self.run_command("antinuke status")).replies[0]
		for part in ("I need **View Audit Log**", "above them: **High**", "aren't trusted: **user61**") :
			self.assertIn(part, text)

	async def test_only_the_owner_switches_the_module_off(self) :
		self.assertIn("only the server owner", why_not_off(self.member(ADMIN)))
		self.assertIsNone(why_not_off(self.member(OWNER)))


class TestListener(unittest.IsolatedAsyncioTestCase) :

	async def test_one_failure_does_not_stop_the_rest(self) :
		order = []

		def broken(entry) :
			raise RuntimeError("no")

		with patch.object(listener, "ON_ENTRY", [broken, order.append]), self.assertLogs(level="ERROR") :
			await listener.AuditLogListener(None).on_audit_log_entry_create(MagicMock())
		self.assertEqual(len(order), 1)
		self.assertIs(listener.ON_ENTRY[0], AntiNuke.on_entry)


if __name__ == "__main__" :
	unittest.main()
