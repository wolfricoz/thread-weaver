"""Tests for staff mode sessions (classes/staffmode/Sessions.py, runbook items 17-2 and 17-7).

A session lasts as long as was chosen and always ends: also when the bot was away at that moment, when the database is
down, when the module is switched off, and after a crash halfway the start. Nobody keeps the role without one.
"""
import asyncio
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from sqlalchemy.exc import OperationalError

from tests.test_modules import test_staffmode_settings as base
from classes.gdpr import Registry, Sources  # noqa: F401
from classes.kernel import Modules, Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.permissions.Overrides import bits
from classes.safety import AntiNuke, Panic, ServerSnapshots
from classes.staffmode import Approvals, ApproverGuards, DeleteCap, Givers, Protected, Role, Sessions, Settings, Setup, StrictMode, Summary, Watch
from classes.staffmode.Settings import StaffModeError
from classes.support import RetentionPolicy
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.StaffModeTransactions import StaffModeTransactions
from listeners.MemberJoins import MemberJoins
from listeners.MemberRoles import MemberRoles
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_antinuke import SECOND
from tests.test_modules.test_permission_access import ADMIN, GUILD, MEMBERS, MOD, MOD_ROLE, OTHER, OWNER
from tests.test_modules.test_permission_writer import http_error

DOWN = OperationalError("UPDATE", {}, Exception("down"))
REASON = "Moving the event channels"


class SessionCase(base.StaffModeCase) :
	"""Staff mode without approval, unless a test asks for it."""

	def setUp(self) :
		super().setUp()
		for store in (Sessions.reset, ServerSnapshots.reset, ApproverGuards.reset, Givers.reset, Protected.reset, DeleteCap.reset,
		              Summary.reset, StrictMode.reset) :
			store()
			self.addCleanup(store)
		for place, name in ((Givers, "WAIT"), (Summary, "LATE")) :
			patcher = patch.object(place, name, 0 if name == "WAIT" else 0.05)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.addCleanup(Scheduler._handlers.pop, Sessions.END_KIND, None)
		self.addCleanup(Scheduler._handlers.pop, StrictMode.DELETE_KIND, None)
		self.addCleanup(Approvals.register, None)

	async def set_up(self, *requesters, approval=False) :
		await super().set_up(*requesters)
		if not approval :
			Setup.set_approval(self.owner, False)

	async def start(self, user_id=MOD, minutes=60) -> str :
		return await self.settled(Approvals.request(self.member(user_id), minutes, REASON))

	async def looked(self) :
		await self.settled(Watch.look(self.guild))

	def elevated(self, user_id=MOD) -> bool :
		return Settings.role_id(GUILD) in self.roles(user_id)

	def session(self, row_id=None) :
		with StaffModeTransactions().createsession() as session :
			rows = session.query(Sessions.StaffModeSessions).order_by(Sessions.StaffModeSessions.id).all()
		return next(row for row in rows if row.id == row_id) if row_id else rows[-1]

	def later(self, **time) :
		"""From now on it's this much later."""
		patcher = patch.object(Sessions, "now", return_value=datetime.now(timezone.utc) + timedelta(**time))
		patcher.start()
		self.addCleanup(patcher.stop)
		for place in (Approvals, StrictMode) :
			patcher = patch.object(place, "now", Sessions.now)
			patcher.start()
			self.addCleanup(patcher.stop)

	def restart(self) :
		self.forget()
		Sessions.reset()
		Settings.reset()
		ApproverGuards.reset()
		Givers.reset()
		Protected.reset()
		DeleteCap.reset()
		Summary.reset()
		StrictMode.reset()

	async def due(self, when) :
		"""The minute's check of timed actions."""
		Scheduler.run_due(when)
		await self.settled(asyncio.sleep(0))


class TestStarting(SessionCase) :

	async def test_a_session_lasts_as_long_as_chosen(self) :
		await self.set_up()
		for minutes in (15, 60) :
			with self.subTest(minutes=minutes) :
				self.assertIn("is in staff mode", await self.start(minutes=minutes))
				row, action = self.session(), Scheduler.pending(GUILD, Sessions.END_KIND)[0]
				self.assertTrue(self.elevated())
				self.assertEqual(row.ends_at - row.started_at, timedelta(minutes=minutes))
				self.assertEqual((action.run_at, action.target_id), (row.ends_at, MOD))
				self.assertIsNotNone(ServerSnapshots.read(self.guild, row.snapshot_id))
				await self.due(row.ends_at - timedelta(seconds=5))
				self.assertTrue(self.elevated())
				with patch.object(Sessions, "now", return_value=row.ends_at) :
					await self.due(row.ends_at)
				self.assertFalse(self.elevated())
				self.assertEqual((self.session().status, self.session().end_reason), ("expired", "the time is up"))
		self.assertIn(REASON, self.logged())

	async def test_one_session_per_person(self) :
		await self.set_up()
		results = await self.settled(asyncio.gather(*(Approvals.request(self.member(MOD), 15, REASON) for _ in range(3)),
		                                            return_exceptions=True))
		self.assertEqual(sum(isinstance(result, StaffModeError) for result in results), 2)
		with self.assertRaisesRegex(StaffModeError, "already") :
			await self.start()
		await self.start(SECOND)
		self.assertEqual(set(Sessions.running(GUILD)), {MOD, SECOND})

	async def test_no_cooldown(self) :
		await self.set_up()
		for _ in range(2) :
			await self.start()
			await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
			self.assertFalse(self.elevated())

	async def test_who_cant_ask(self) :
		with self.assertRaisesRegex(StaffModeError, "is off") :
			await self.start()
		await self.set_up()
		with self.assertRaisesRegex(StaffModeError, "staff role") :
			await self.start(OTHER)
		with self.assertRaisesRegex(StaffModeError, "own this server") :
			await self.start(OWNER)
		with self.assertRaisesRegex(StaffModeError, "1 hour at most") :
			await self.start(minutes=240)
		with self.assertRaises(StaffModeError) :
			await self.start(minutes=61)
		for reason in ("", "  a  ", "x" * 301) :
			with self.assertRaises(StaffModeError) :
				Sessions.ask(self.member(MOD), 15, reason)
		self.member(MOD).timed_out_until = datetime.now(timezone.utc) + timedelta(hours=1)
		with self.assertRaisesRegex(StaffModeError, "timed out") :
			await self.start()
		self.member(MOD).timed_out_until = None
		AntiNukeTransactions().quarantine(GUILD, MOD, [MOD_ROLE], "kick")
		with self.assertRaisesRegex(StaffModeError, "anti-nuke") :
			await self.start()
		self.assertEqual(StaffModeTransactions().active(GUILD), [])

	async def test_nothing_starts_without_the_safety_nets(self) :
		await self.set_up()
		with patch.object(ServerSnapshots, "before_acting", return_value=None) :
			with self.assertRaisesRegex(StaffModeError, "couldn't save the channels") :
				await self.start()
		bot_role = self.role_of(base.BOT_ROLE)
		bot_role._permissions &= ~bits("view_audit_log")
		with self.assertRaisesRegex(StaffModeError, "View Audit Log") :
			await self.start()
		bot_role._permissions |= bits("view_audit_log")
		self.assertFalse(self.elevated())
		self.assertIn("is in staff mode", await self.start())

	async def test_the_role_is_corrected_before_anyone_gets_it(self) :
		await self.set_up()
		role = Role.role(self.guild)
		role._permissions = bits("administrator")
		self.server.state.http.edit_role.side_effect = http_error(500)
		with self.assertLogs(level="WARNING"), self.assertRaisesRegex(StaffModeError, "nobody gets it") :
			await self.start()
		self.assertFalse(self.elevated())
		self.server.state.http.edit_role.side_effect = self.edit_role
		await self.start()
		self.assertEqual(role.permissions.value, bits("manage_channels"))

	async def test_discord_refuses_the_role(self) :
		await self.set_up()
		self.server.state.http.add_role = AsyncMock(side_effect=http_error(500))
		with self.assertLogs(level="WARNING"), self.assertRaisesRegex(StaffModeError, "couldn't start") :
			await self.start()
		self.assertEqual((self.session().status, self.session().end_reason), ("ended", "it couldn't start"))
		self.server.state.http.remove_role.assert_awaited()  # Discord may have given it and only failed to say so

	async def test_nothing_is_given_that_isnt_saved(self) :
		await self.set_up()
		with patch.object(StaffModeTransactions, "commit", side_effect=DOWN), self.assertRaises(OperationalError) :
			await self.start()
		self.server.state.http.add_role.assert_not_called()


class TestEnding(SessionCase) :

	async def test_the_bot_was_away_at_the_end(self) :
		await self.set_up()
		await self.start()
		self.restart()
		self.later(hours=5)
		await self.settled(self.staff.check_after_a_start())
		self.assertFalse(self.elevated())
		self.assertEqual(self.session().status, "expired")
		self.assertIn("the time is up", self.logged())

	async def test_a_restart_before_the_end_changes_nothing(self) :
		await self.set_up()
		await self.start()
		self.restart()
		await self.settled(self.staff.check_after_a_start())
		self.assertTrue(self.elevated())

	async def test_a_crash_before_the_role_was_given(self) :
		await self.set_up()
		row = Sessions.ask(self.member(MOD), 60, REASON)
		moment = datetime.now(timezone.utc)
		StaffModeTransactions().answer(row.id, "active", started_at=moment, ends_at=moment + timedelta(hours=1))
		await self.looked()
		self.assertEqual(self.session().status, "active", "Discord can be a moment behind")
		self.later(minutes=2)
		await self.looked()
		self.assertEqual(self.session().status, "ended")
		self.assertFalse(self.elevated())

	async def test_without_the_timed_action(self) :
		await self.set_up()
		await self.start()
		Scheduler.cancel(GUILD, Sessions.END_KIND)
		self.later(minutes=61)
		await self.looked()
		self.assertFalse(self.elevated())

	async def test_the_role_goes_also_when_the_database_is_down(self) :
		await self.set_up()
		await self.start()
		self.later(minutes=61)
		with patch.object(StaffModeTransactions, "commit", side_effect=DOWN), self.assertLogs(level="ERROR") :
			await self.looked()
		self.assertFalse(self.elevated())
		await self.looked()
		self.assertEqual(self.session().status, "expired")

	async def test_the_role_cant_be_taken(self) :
		await self.set_up()
		await self.start()
		self.later(minutes=61)
		self.server.state.http.remove_role = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		with self.assertLogs(level="ERROR") :
			await self.looked()
			await self.looked()
		self.alerts.assert_called_once()
		self.assertIn("Act now", self.alert())
		self.server.state.http.remove_role = AsyncMock(side_effect=self.remove_role)
		await self.looked()
		self.assertFalse(self.elevated(), "it keeps trying")

	async def test_switching_off_ends_it(self) :
		await self.set_up()
		for switch_off in (lambda : self.settled(Setup.switch(self.owner, False)),
		                   lambda : self.module("DISABLED")) :
			await self.start()
			await switch_off()
			await self.looked()
			self.assertFalse(self.elevated())
			self.assertEqual((self.session().status, self.session().end_reason), ("revoked", "staff mode was switched off"))
			await self.module("ENABLED")
			await self.settled(Setup.switch(self.owner, True))

	async def module(self, value) :
		self.setting(Modules.get(Modules.SAFETY).key, value)

	async def test_panic_mode_ends_it(self) :
		await self.set_up()
		await self.start()
		with patch.object(Panic, "state", return_value=SimpleNamespace()) :
			await self.looked()
			self.assertFalse(self.elevated())
			with self.assertRaisesRegex(StaffModeError, "Panic mode") :
				await self.start()

	async def test_losing_the_staff_role_ends_it(self) :
		await self.set_up()
		await self.start()
		before = self.member(MOD)
		self.server.add_member(MOD, [Settings.role_id(GUILD)])
		await self.settled(MemberRoles(None).on_member_update(before, self.member(MOD)))
		self.assertFalse(self.elevated())
		self.assertEqual(self.session().status, "revoked")

	async def test_leaving_and_coming_back(self) :
		await self.set_up()
		await self.start()
		roles = self.roles(MOD)
		self.guild._remove_member(self.member(MOD))
		self.server.state.http.get_member = AsyncMock(side_effect=http_error(404, discord.NotFound))
		bot = SimpleNamespace(get_guild=lambda i : self.guild)
		await self.settled(MemberRoles(bot).on_raw_member_remove(SimpleNamespace(guild_id=GUILD, user=SimpleNamespace(id=MOD))))
		self.assertEqual(self.session().end_reason, "they left the server")
		self.server.add_member(MOD, roles)  # another bot gives roles back
		await self.settled(MemberJoins(bot).on_member_join(self.member(MOD)))
		self.assertFalse(self.elevated())

	async def test_a_removal_of_data_ends_it(self) :
		"""/gdpr removal makes the timed action due at once. The session itself stays on record, for a year."""
		await self.set_up()
		await self.start()
		self.assertEqual(Registry.erase(MOD), [])
		await self.due(datetime.now(timezone.utc) + timedelta(seconds=5))
		self.assertFalse(self.elevated())
		self.assertIsNone(StaffModeTransactions().open_row(GUILD, MOD))
		row, = StaffModeTransactions().recent(GUILD, MOD, datetime(2020, 1, 1, tzinfo=timezone.utc))
		self.assertEqual((row.member_id, row.status, row.end_reason), (MOD, "expired", "their data was removed"))

	async def test_old_sessions_are_deleted_after_a_year(self) :
		await self.set_up()
		await self.start()
		purge = next(purge for purge in RetentionPolicy.registered() if purge.name == "staff mode")
		StaffModeTransactions().change(self.session().id, requested_at=datetime.now(timezone.utc) - timedelta(days=366))
		self.assertEqual((purge.days, purge.run(purge.days)), (365, 0), "a session that runs stays")
		await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
		self.assertEqual(purge.run(purge.days), 1)


class TestWithoutASession(SessionCase) :

	async def give_by_hand(self, user_id=OTHER, by=ADMIN) :
		role, before = Role.role(self.guild), self.member(user_id)
		self.server.add_member(user_id, {*self.roles(user_id), role.id})
		await MemberRoles(None).on_member_update(before, self.member(user_id))
		await self.happens(self.entry(discord.AuditLogAction.member_role_update, target=user_id, by=by, *[
			{"key" : "$add", "new_value" : [{"id" : str(role.id), "name" : role.name}]}]))

	async def test_given_by_hand(self) :
		await self.set_up()
		await self.give_by_hand()
		self.assertFalse(self.elevated(OTHER))
		self.alerts.assert_called_once()
		self.assertIn(f"<@{OTHER}> had the Staff mode role from <@{ADMIN}>", self.alert())
		self.assertIn("without a staff mode session", self.logged())

	async def test_also_while_the_module_is_off_and_after_a_restart(self) :
		await self.set_up()
		self.setting(Modules.get(Modules.SAFETY).key, "DISABLED")
		self.server.add_member(OTHER, [MEMBERS, Settings.role_id(GUILD)])
		self.restart()
		await self.settled(self.staff.check_after_a_start())
		self.assertFalse(self.elevated(OTHER))

	async def test_no_false_alarm_after_a_normal_end(self) :
		"""The bot's memory still has the role for a moment."""
		await self.set_up()
		await self.start()
		with_role = self.member(MOD)
		await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
		self.guild._add_member(with_role)
		await self.looked()
		self.assertFalse(self.elevated())
		self.alerts.assert_not_called()

	async def test_given_again_right_after_the_end(self) :
		await self.set_up()
		await self.start()
		await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
		await self.give_by_hand(MOD)
		self.assertFalse(self.elevated())

	async def test_someone_in_staff_mode_keeps_it(self) :
		await self.set_up()
		before = self.member(MOD)
		await self.start()
		await self.settled(MemberRoles(None).on_member_update(before, self.member(MOD)))
		self.assertTrue(self.elevated())
		self.alerts.assert_not_called()


class TestEndingByHand(SessionCase) :

	async def end(self, by, user_id=None) -> str :
		return await self.settled(Approvals.end(self.member(by), user_id))

	async def test_by_the_member(self) :
		await self.set_up()
		await self.start()
		self.assertIn("Your staff mode has ended", await self.end(MOD))
		self.assertFalse(self.elevated())
		self.assertEqual((self.session().status, self.session().ended_by), ("ended", MOD))
		self.assertEqual(Scheduler.pending(GUILD, Sessions.END_KIND), [])
		with self.assertRaisesRegex(StaffModeError, "aren't in staff mode") :
			await self.end(MOD)

	async def test_by_an_approver_or_the_owner(self) :
		await self.set_up()
		Setup.add_approver(self.owner, self.member(base.APPROVER))
		for by in (base.APPROVER, OWNER) :
			await self.start()
			self.assertIn("has ended", await self.end(by, MOD))
			self.assertFalse(self.elevated())
			self.assertEqual((self.session().status, self.session().ended_by), ("revoked", by))
			self.assertIn(f"ended by <@{by}>", self.logged())

	async def test_not_by_anyone_else(self) :
		await self.set_up()
		await self.start()
		for by in (OTHER, ADMIN, SECOND) :
			with self.assertRaisesRegex(StaffModeError, "Only the server owner and approvers") :
				await self.end(by, MOD)
			with self.assertRaisesRegex(StaffModeError, "Only the server owner can end everyone") :
				await Approvals.end_all(self.member(by))
		self.assertTrue(self.elevated())

	async def test_everyone(self) :
		await self.set_up()
		await self.start()
		await self.start(SECOND)
		self.server.add_member(OTHER, [MEMBERS, Settings.role_id(GUILD)])  # by hand
		self.assertIn("ended 2 sessions", await self.settled(Approvals.end_all(self.owner)))
		for user_id in (MOD, SECOND, OTHER) :
			self.assertFalse(self.elevated(user_id))
		self.assertEqual(Sessions.running(GUILD), {})

	async def test_requests_are_closed_too(self) :
		await self.set_up(approval=True)
		for work in (lambda : self.end(MOD), lambda : self.end(OWNER, MOD), lambda : Approvals.end_all(self.owner)) :
			Sessions.ask(self.member(MOD), 15, REASON)
			await self.settled(work())
			self.assertEqual(self.session().status, "denied")
		with self.assertRaisesRegex(StaffModeError, "no open request") :
			await self.end(OWNER, MOD)

	async def test_the_commands(self) :
		await self.set_up()
		self.assertIn("is in staff mode", await self.staffmode("request", SimpleNamespace(value=15), REASON, user_id=MOD))
		self.assertIn("now ends", await self.staffmode("extend", SimpleNamespace(value=15), REASON, user_id=MOD))
		self.assertIn(f"now:** <@{MOD}> (until", await self.staffmode("status"))
		self.assertIn("has ended", await self.staffmode("end", user_id=MOD))
		self.assertIn("now:** nobody", await self.staffmode("status"))
		self.assertIn("Only the server owner", await self.staffmode("endall", user_id=ADMIN))
		self.assertIn("ended 0 sessions", await self.staffmode("endall"))


class TestSummary(SessionCase) :

	def summaries(self) -> list[str] :
		return [text for text in (call.args[2].text for call in self.log.call_args_list) if "Staff mode summary" in text]

	async def finish(self) -> str :
		await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
		self.assertEqual(len(self.summaries()), 1)
		return self.summaries()[0]

	async def test_what_they_did(self) :
		await self.set_up()
		await self.start()
		actions = discord.AuditLogAction
		await self.happens(actions.channel_create, actions.channel_create, target=500, by=MOD)
		await self.happens(actions.channel_update, target=501, by=MOD)
		await self.happens(actions.channel_delete, target=502, by=MOD)
		await self.happens(actions.kick, target=OTHER, by=MOD)
		await self.happens(actions.channel_create, target=503, by=SECOND)
		text = await self.finish()
		for line in ("Channels made: **2**", "Channels changed: **1**", "Channels deleted: **1**", "Members kicked: **1**", REASON,
		             "they ended it", "No approval", "<#500>, <#501>") :
			self.assertIn(line, text)
		without_times = re.sub(r"<t:\d+(:\w)?>", "", text)  # a time can have the same digits as an ID
		for other in ("502", "503", f"<@{OTHER}>") :
			self.assertNotIn(other, without_times)

	async def test_nothing_done(self) :
		await self.set_up()
		await self.start()
		self.assertIn("changed nothing", await self.finish())

	async def test_after_a_restart(self) :
		await self.set_up()
		await self.start()
		await self.happens(discord.AuditLogAction.channel_create, target=500, by=MOD)
		self.restart()
		await self.happens(discord.AuditLogAction.channel_create, target=501, by=MOD)
		self.assertIn("Channels made: **2**", await self.finish())

	async def test_what_arrives_late(self) :
		await self.set_up()
		await self.start()
		entries = [self.entry(action, target=500, by=MOD) for action in
		           (discord.AuditLogAction.channel_update, discord.AuditLogAction.channel_delete)]

		async def end_first() :
			await Sessions.end(self.guild, MOD, "ended", "they ended it", MOD)
			for entry in entries :
				Summary.on_entry(entry)

		await self.settled(end_first())
		self.assertIn("Channels changed: **1**", self.summaries()[0])
		self.assertIn("Channels deleted: **1**", self.summaries()[0])

	async def test_it_stays_small(self) :
		await self.set_up()
		await self.start()
		await self.happens(*[self.entry(discord.AuditLogAction.channel_update, target=5000 + i, by=MOD) for i in range(60)])
		self.assertEqual(len(json.loads(self.session().actions)["touched"]), Summary.MAX_TOUCHED)
		self.assertIn("Channels changed: **60**", await self.finish())


if __name__ == "__main__" :
	unittest.main()
