"""Tests for temporary roles and permissions (classes/permissions/Temporary.py, /permissions temporary, runbook item 17-9).

What is given always ends: on time, after a restart, after errors, and it never comes back through an undo, a restored
channel or the roles that anti-nuke gives back.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from tests.test_modules import test_snapshots, test_staffmode_settings as base
from classes.gdpr import Registry, Sources  # noqa: F401
from classes.kernel import Modules, Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.permissions import Temporary, Undo, Writer
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits
from classes.permissions.Temporary import CHANNEL_KIND, ENDED_KIND, ROLE_KIND, TemporaryError
from classes.safety import AntiNuke, Lockdown
from classes.safety.Lockdown import LOCK
from classes.staffmode import Setup
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.ScheduledActionTransactions import ScheduledActionTransactions
from modules.Permissions import PermissionCommands
from tests.test_modules.test_permission_access import (ADMIN, ADMINS, CATEGORY, GENERAL, GUILD, MEMBERS, MOD, MOD_ROLE,
                                                       OTHER, OWNER, SEND, SYNCED)
from tests.test_modules.test_permission_writer import http_error
from tests.test_modules.test_staffmode_settings import APPROVERS

PLAIN = 26
ALLOW, DENY = SimpleNamespace(value="allow"), SimpleNamespace(value="deny")
SOMEONE = Target(MEMBER, OTHER)


class TemporaryCase(base.StaffModeCase, test_snapshots.SnapshotCase) :

	def setUp(self) :
		super().setUp()
		self.cog = PermissionCommands(SimpleNamespace(get_guild=lambda guild_id : self.guild if guild_id == GUILD else None))
		for kind in (ROLE_KIND, CHANNEL_KIND, ENDED_KIND) :
			self.addCleanup(Scheduler._handlers.pop, kind, None)

	def use(self, bot_permissions) :
		super().use(bot_permissions)
		self.guild._add_role(discord.Role(guild=self.guild, state=self.server.state,
		                                  data=self.server.role(PLAIN, "Helper", 2, 0)))

	async def give(self, by=ADMIN, to=OTHER, role_id=PLAIN, hours=4) -> str :
		return await self.settled(Temporary.give_role(self.member(by), self.member(to), self.role_of(role_id), hours))

	async def allow(self, state=ALLOW, target=None, channel=GENERAL, permission="create_public_threads", hours=4, by=ADMIN) -> str :
		"""/permissions temporary channel, confirmed."""
		interaction = await self.ask(state, target, channel, permission, hours, by)
		return await self.confirmed(interaction, by)

	async def ask(self, state=ALLOW, target=None, channel=GENERAL, permission="create_public_threads", hours=4, by=ADMIN) :
		return await self.cmd("temporary channel", user_id=by, channel=self.guild.get_channel(channel),
		                      target=target or self.member(OTHER), permission=permission, state=state, hours=hours)

	async def cmd(self, name, user_id=ADMIN, **kwargs) :
		return await self.settled(self.run_command(name, user_id=user_id, **kwargs))

	async def after(self, **time) :
		"""The minute's check of timed actions, this much later."""
		moment = datetime.now(timezone.utc) + timedelta(**time)
		with patch.object(Temporary, "_now", return_value=moment) :
			Scheduler.run_due(moment)
			await self.settled(test_snapshots.asyncio.sleep(0))

	def override(self, channel_id=GENERAL, target=SOMEONE) -> Override :
		return self.server.get(channel_id).get(target, Override())

	def given(self) -> list :
		return Temporary.current(self.guild)


class TestRoles(TemporaryCase) :

	async def test_it_comes_off_on_time(self) :
		self.assertIn("until", await self.give())
		self.assertEqual(self.roles(OTHER), {MEMBERS, PLAIN})
		await self.after(hours=3, minutes=59)
		self.assertEqual(self.roles(OTHER), {MEMBERS, PLAIN})
		self.forget()  # a restart
		await self.after(hours=4, minutes=1)
		self.assertEqual(self.roles(OTHER), {MEMBERS})
		self.assertEqual(self.given(), [])
		self.assertIn("was temporary, and has ended", self.logged())

	async def test_also_with_the_module_off(self) :
		await self.give()
		self.setting(Modules.get(Modules.SAFETY).key, "DISABLED")
		await self.after(hours=5)
		self.assertEqual(self.roles(OTHER), {MEMBERS})

	async def test_who_may_give_what(self) :
		self.staff_group()
		for by, role_id, why in ((MOD, PLAIN, "need the \\*\\*Manage Roles"), (ADMIN, ADMINS, "highest role"),
		                         (OWNER, ADMINS, "too powerful"), (OWNER, GUILD, "Everyone already")) :
			with self.subTest(by=by, role=role_id), self.assertRaisesRegex(TemporaryError, why) :
				await self.give(by, role_id=role_id)
		self.role_of(MOD_ROLE)._permissions = bits("manage_roles")
		with self.assertRaisesRegex(TemporaryError, "highest role") :
			await self.give(MOD, role_id=MOD_ROLE)
		await self.give(MOD)
		for hours in (0, 721) :
			with self.assertRaises(TemporaryError) :
				await self.give(hours=hours)

	async def test_staff_modes_roles(self) :
		await self.set_up()
		Setup.set_approver_role(self.owner, self.role_of(APPROVERS))
		for role_id in (base.Settings.role_id(GUILD), APPROVERS) :
			with self.assertRaisesRegex(TemporaryError, "staff mode|Staff mode") :
				await self.give(OWNER, role_id=role_id)
			with self.assertRaisesRegex(TemporaryError, "can't be used here") :
				Temporary.plan(self.owner, self.server.channel(GENERAL), self.role_of(role_id), "send_messages", True, 1)

	async def test_a_role_they_have_already(self) :
		with self.assertRaisesRegex(TemporaryError, "already") :
			await self.give(role_id=MEMBERS)
		await self.give()
		with self.assertRaisesRegex(TemporaryError, "already") :
			await self.give()

	async def test_the_end_is_saved_first(self) :
		with patch.object(ScheduledActionTransactions, "add", side_effect=RuntimeError), self.assertRaises(RuntimeError) :
			await self.give()
		self.server.state.http.add_role.assert_not_called()

	async def test_discord_fails_to_give_it(self) :
		"""After an error, Discord may have given it after all."""
		async def given_and_failed(*args, **kwargs) :
			await self.add_role(*args, **kwargs)
			raise http_error(500)

		self.server.state.http.add_role = AsyncMock(side_effect=given_and_failed)
		with self.assertLogs(level="WARNING"), self.assertRaisesRegex(TemporaryError, "didn't let me") :
			await self.give()
		await self.after(minutes=1)
		self.assertEqual(self.roles(OTHER), {MEMBERS})

	async def test_it_keeps_trying(self) :
		await self.give()
		self.server.state.http.remove_role = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		await self.after(hours=5)
		await self.after(hours=7)
		self.assertEqual(self.logged().count("will keep trying"), 1)
		self.assertEqual(len(self.given()), 1)
		self.server.state.http.remove_role = AsyncMock(side_effect=self.remove_role)
		await self.after(hours=9)
		self.assertEqual((self.roles(OTHER), self.given()), ({MEMBERS}, []))

	async def test_while_discord_is_down(self) :
		await self.give()
		self.guild.unavailable = True
		await self.after(hours=5)
		self.guild.unavailable = False
		await self.after(hours=5, minutes=6)
		self.assertEqual(self.roles(OTHER), {MEMBERS})

	async def test_anti_nuke_doesnt_give_it_back(self) :
		await self.give()
		AntiNukeTransactions().quarantine(GUILD, OTHER, [MEMBERS, PLAIN], "kick")
		self.server.add_member(OTHER, [])
		await self.after(hours=5)
		await self.settled(AntiNuke.restore(self.guild, OTHER, self.owner))
		self.assertEqual(self.roles(OTHER), {MEMBERS})

	async def test_a_removal_of_data(self) :
		await self.give()
		self.assertEqual(Registry.erase(OTHER), [])
		await self.after(minutes=1)
		self.assertEqual((self.roles(OTHER), self.given()), ({MEMBERS}, []))


class TestPermissions(TemporaryCase) :

	async def test_it_goes_back_on_time(self) :
		for before in (Override(), Override(deny=bits("create_public_threads")), Override(allow=SEND)) :
			with self.subTest(before=before) :
				self.server.set(GENERAL, {SOMEONE : before} if before else {})
				self.assertIn("1 of 1 channel changed", await self.allow())
				self.assertTrue(self.override().allow & bits("create_public_threads"))
				self.forget()
				await self.after(hours=3)
				self.assertTrue(self.override().allow & bits("create_public_threads"))
				await self.after(hours=4, minutes=1)
				self.assertEqual(self.override(), before)
				self.assertEqual(self.given(), [])

	async def test_deny_for_a_role(self) :
		role = Target(ROLE, MOD_ROLE)
		before = self.override(target=role)
		await self.allow(DENY, self.role_of(MOD_ROLE), permission="send_messages")
		self.assertEqual(self.override(target=role).deny & SEND, SEND)
		await self.after(hours=5)
		self.assertEqual(self.override(target=role), before)

	async def test_nothing_happens_without_confirming(self) :
		interaction = await self.ask()
		self.assertIn("ends by itself", interaction.replies[0])
		self.assertEqual((self.given(), self.override()), ([], Override()))

	async def test_nobody_gives_what_they_dont_have(self) :
		self.staff_group()
		interaction = await self.ask(permission="manage_channels", by=MOD)
		self.assertIn("can't hand out", interaction.replies[0])
		self.assertIsNone(interaction.confirm)

	async def test_what_is_refused(self) :
		self.server.set(GENERAL, {SOMEONE : Override(allow=SEND)})
		for options, why in (({"permission" : "administrator"}, "from the list"), ({"permission" : "send_messages"}, "already"),
		                     ({"hours" : 0}, "1 to 720")) :
			self.assertIn(why, (await self.ask(**options)).replies[0])
		self.assertNotIn("administrator", Temporary.PERMISSIONS)
		await self.allow()
		self.assertIn("already", (await self.ask()).replies[0])

	async def test_confirmed_twice(self) :
		first, second = await self.ask(), await self.ask()
		await self.confirmed(first)
		await self.confirmed(second)
		self.assertEqual(len(self.given()), 1)

	async def test_what_staff_changed_since_stays(self) :
		await self.allow()
		self.server.set(GENERAL, {SOMEONE : Override(deny=bits("create_public_threads"))})
		await self.after(hours=5)
		self.assertEqual(self.override(), Override(deny=bits("create_public_threads")))
		self.assertEqual(self.given(), [])

	async def test_a_locked_channel(self) :
		before = self.server.get(GENERAL)
		await self.allow(permission="send_messages")
		channel = self.guild.get_channel(GENERAL)
		await self.settled(Lockdown.lock(self.guild, LOCK, [channel], OWNER, summary="Lock"))
		await self.after(hours=5)
		self.assertEqual(len(self.given()), 1)
		await self.settled(Lockdown.unlock(self.guild, LOCK, [channel], OWNER, summary="Unlock"))
		await self.after(hours=5, minutes=6)
		self.assertEqual((self.server.get(GENERAL), self.given()), (before, []))

	async def test_discord_refuses(self) :
		await self.allow()
		self.server.errors[GENERAL] = http_error(403, discord.Forbidden)
		await self.after(hours=5)
		self.assertIn("will keep trying", self.logged())
		await self.after(hours=5, minutes=30)
		self.server.errors.clear()
		await self.after(hours=7)
		self.assertEqual((self.override(), self.given()), (Override(), []))

	async def test_it_couldnt_be_given(self) :
		self.server.errors[GENERAL] = http_error(403, discord.Forbidden)
		await self.allow()
		self.server.errors.clear()
		await self.after(minutes=1)
		self.assertEqual((self.override(), self.given()), (Override(), []))

	async def test_undo(self) :
		await self.allow()
		await self.confirmed(await self.cmd("undo"))
		self.assertEqual(self.override(), Override())
		await self.after(hours=5)
		self.assertEqual((self.override(), self.given()), (Override(), []))

	async def test_undoing_another_change_doesnt_bring_it_back(self) :
		"""The copy from before the other change has the temporary permission in it."""
		await self.allow()
		job = Writer.PermissionWriter(self.guild, [Writer.change(self.guild.get_channel(GENERAL), self.guild.default_role,
		                                                         Override(deny=SEND))], Writer.SET, ADMIN, "Set").start()
		await self.settled(job.wait())
		await self.after(hours=5)
		found = Undo.last(self.guild, ADMIN)
		self.assertEqual(found.change.kind, Writer.SET)
		await self.settled(found.writer.start().wait())
		self.assertEqual(self.override(), Override())

	async def test_a_restored_channel(self) :
		await self.allow()
		snapshot = self.take()
		await self.delete(GENERAL)
		await self.restore(snapshot)
		new = self.one("general")
		self.assertTrue(self.override(new.id).allow & bits("create_public_threads"))
		await self.after(hours=5)
		self.assertEqual((self.override(new.id), self.given()), (Override(), []))

	async def test_a_channel_that_left_its_category(self) :
		"""It took a copy of the category's permissions, with the temporary one in it."""
		before = self.server.get(CATEGORY)
		await self.allow(channel=CATEGORY)
		self.assertTrue(self.override(SYNCED).allow & bits("create_public_threads"), "it follows its category")
		mods = Target(ROLE, MOD_ROLE)
		self.server.set(SYNCED, {**self.server.get(SYNCED), mods : Override(allow=SEND)})
		await self.after(hours=5)
		self.assertEqual((self.server.get(CATEGORY), self.server.get(SYNCED)), (before, {**before, mods : Override(allow=SEND)}))
		self.assertEqual(self.given(), [])

	async def test_a_channel_that_still_follows(self) :
		before = self.server.get(CATEGORY)
		await self.allow(channel=CATEGORY)
		await self.after(hours=5)
		self.assertEqual((self.server.get(CATEGORY), self.server.get(SYNCED)), (before, before))

	async def test_a_copy_of_a_channel_inside(self) :
		await self.allow(channel=CATEGORY)
		snapshot = self.take()
		await self.after(hours=5)
		saved = Temporary.without_ended(GUILD, SYNCED, snapshot.overrides(SYNCED), snapshot.taken_at)
		self.assertTrue(snapshot.overrides(SYNCED)[SOMEONE].allow & bits("create_public_threads"))
		self.assertFalse(saved[SOMEONE].allow)

	async def test_a_channel_restored_after_the_end(self) :
		await self.allow()
		snapshot = self.take()
		await self.after(hours=5)
		await self.delete(GENERAL)
		await self.restore(snapshot)
		self.assertEqual(self.override(self.one("general").id), Override())

	async def test_a_removal_of_data(self) :
		await self.allow()
		self.assertEqual(Registry.erase(OTHER), [])
		await self.after(minutes=1)
		self.assertEqual(self.override(), Override())
		self.assertEqual(Scheduler.pending(GUILD), [], "their ID isn't written down again")

	async def test_what_ended_is_forgotten_after_the_copies(self) :
		await self.allow()
		await self.after(hours=5)
		self.assertEqual(len(Scheduler.pending(GUILD, ENDED_KIND)), 1)
		await self.after(days=10)
		self.assertEqual(Scheduler.pending(GUILD, ENDED_KIND), [])


class TestTheCommands(TemporaryCase) :

	async def test_list_and_end(self) :
		self.assertIn("Nothing is temporary", (await self.cmd("temporary list")).replies[0])
		self.assertIn("until", (await self.cmd("temporary role", member=self.member(OTHER), role=self.role_of(PLAIN),
		                                       hours=2)).replies[0])
		await self.allow()
		text = (await self.cmd("temporary list")).replies[0]
		self.assertLess(text.index(f"<@&{PLAIN}>"), text.index("Create Public Threads"), "the first to end is first")
		pick = self.command("temporary end")._params["which"].autocomplete
		choices = await pick(self.interaction(), "")
		self.assertEqual(len(choices), 2)
		self.assertEqual(await pick(self.interaction(OTHER), ""), [])
		for choice in choices :
			self.assertIn("has ended", (await self.cmd("temporary end", which=choice.value)).replies[0])
		self.assertEqual((self.roles(OTHER), self.override(), self.given()), ({MEMBERS}, Override(), []))
		self.assertIn("isn't temporary any more", (await self.cmd("temporary end", which=choices[0].value)).replies[0])
		self.assertIn("isn't temporary any more", (await self.cmd("temporary end", which="nonsense")).replies[0])

	async def test_ending_needs_the_same_power(self) :
		await self.give()
		await self.allow(DENY, permission="manage_channels")
		self.staff_group()
		for action in self.given() :
			with self.assertRaises(TemporaryError) :
				await self.settled(Temporary.end(self.member(MOD), action.id))
		self.assertEqual(len(self.given()), 2)

	async def test_the_permissions_offered(self) :
		found = await self.command("temporary channel")._params["permission"].autocomplete(self.interaction(), "send mess")
		self.assertIn("send_messages", [choice.value for choice in found])
		self.assertLessEqual(len(await self.command("temporary channel")._params["permission"].autocomplete(
			self.interaction(), "")), 25)


if __name__ == "__main__" :
	unittest.main()
