"""Tests for protected channels (classes/staffmode/Protected.py, runbook item 17-6).

Discord itself has to block staff mode there, so the override must be on exactly the picked channels, before anyone gets
the role, and stay there.
"""
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import discord

from tests.test_modules import test_snapshots, test_staffmode_sessions as base
from classes.permissions import Overrides, Undo
from classes.permissions.Overrides import Override, Target, bits
from classes.permissions.Writer import SET, PermissionWriter, change
from classes.safety import Lockdown
from classes.safety.Lockdown import LOCK
from classes.staffmode import Checks, Protected, Role, Settings, Setup
from classes.staffmode.Settings import StaffModeError
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_permission_access import (ADMIN, CATEGORY, FORUM, GENERAL, GUILD, MOD, OWNER, SYNCED, VOICE)
from tests.test_modules.test_permission_writer import http_error

BLOCKED = Override(deny=bits("manage_channels", "manage_roles"))


class ProtectedCase(base.SessionCase, test_snapshots.SnapshotCase) :

	def channel(self, channel_id) -> discord.abc.GuildChannel :
		return self.guild.get_channel(channel_id)

	def blocked(self) -> set[int] :
		"""The channels where Discord blocks the Staff mode role."""
		target = Target.of(Role.role(self.guild))
		return {channel.id for channel in self.guild.channels if Overrides.read(channel).get(target) == BLOCKED}

	async def pick(self, channel_id) -> str :
		return await self.settled(Setup.protect(self.owner, self.channel(channel_id)))


	async def unpick(self, channel_id) -> str :
		return await self.settled(Setup.unprotect(self.owner, self.channel(channel_id)))


class TestPicking(ProtectedCase) :

	async def test_exactly_the_picked_channels(self) :
		await self.set_up()
		before = {channel.id : Overrides.read(channel) for channel in self.guild.channels}
		self.assertIn("is now protected", await self.pick(GENERAL))
		await self.pick(FORUM)
		self.assertEqual(self.blocked(), {GENERAL, FORUM})
		self.assertIn("not protected", await self.unpick(GENERAL))
		self.assertEqual(self.blocked(), {FORUM})
		await self.unpick(FORUM)
		self.assertEqual({channel.id : Overrides.read(channel) for channel in self.guild.channels}, before)

	async def test_a_member_in_staff_mode_cant_touch_it(self) :
		await self.set_up()
		await self.pick(GENERAL)
		await self.start()
		member = self.member(MOD)
		self.assertTrue(self.channel(VOICE).permissions_for(member).manage_channels)
		self.assertFalse(self.channel(GENERAL).permissions_for(member).manage_channels)
		self.assertFalse(self.channel(GENERAL).permissions_for(member).manage_roles)

	async def test_a_category_with_what_is_inside(self) :
		await self.set_up()
		await self.pick(CATEGORY)
		inside = {CATEGORY, *(channel.id for channel in self.channel(CATEGORY).channels)}
		self.assertEqual(self.blocked(), inside)
		with self.assertRaisesRegex(StaffModeError, "because its category is") :
			await self.unpick(SYNCED)
		await self.pick(SYNCED)
		self.assertIn("stays protected", await self.unpick(SYNCED))
		await self.pick(SYNCED)
		await self.unpick(CATEGORY)
		self.assertEqual(self.blocked(), {SYNCED})

	async def test_only_the_owner(self) :
		await self.set_up()
		for work in (Setup.protect, Setup.unprotect) :
			with self.assertRaisesRegex(StaffModeError, "Only the server owner") :
				await work(self.member(ADMIN), self.channel(GENERAL))

	async def test_picked_before_there_is_a_role(self) :
		await self.pick(GENERAL)
		await self.set_up()
		self.assertEqual(self.blocked(), {GENERAL})

	async def test_twice_and_too_many(self) :
		await self.pick(GENERAL)
		with self.assertRaisesRegex(StaffModeError, "already") :
			await self.pick(GENERAL)
		with patch.object(Settings, "MAX_PROTECTED", 1), self.assertRaisesRegex(StaffModeError, "You can pick 1") :
			await self.pick(VOICE)

	async def test_a_locked_channel(self) :
		await self.set_up()
		await self.settled(Lockdown.lock(self.guild, LOCK, [self.channel(GENERAL)], OWNER, summary="Lock"))
		with self.assertRaisesRegex(StaffModeError, "locked") :
			await self.pick(GENERAL)
		self.assertEqual(Settings.protected(GUILD), set())


class TestStaying(ProtectedCase) :

	async def strip(self, channel_id) :
		"""Someone takes the override off."""
		channel = self.channel(channel_id)
		channel._overwrites = [o for o in channel._overwrites if o.id != Settings.role_id(GUILD)]

	async def test_it_comes_back(self) :
		await self.set_up()
		await self.pick(GENERAL)
		await self.strip(GENERAL)
		await self.looked()
		self.assertEqual(self.blocked(), {GENERAL})

	async def test_a_new_channel_in_a_protected_category(self) :
		await self.set_up()
		await self.pick(CATEGORY)
		self.server.add(discord.TextChannel, 777, "fresh", 0, parent=CATEGORY)
		await self.looked()
		self.assertIn(777, self.blocked())

	async def test_a_new_role(self) :
		await self.set_up()
		await self.pick(GENERAL)
		self.guild._remove_role(Settings.role_id(GUILD))
		await self.settled(Setup.switch(self.owner, True))
		self.assertEqual(self.blocked(), {GENERAL})

	async def test_nobody_starts_without_it(self) :
		await self.set_up()
		await self.pick(GENERAL)
		await self.strip(GENERAL)
		self.server.state.http.edit_channel = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		with self.assertRaisesRegex(StaffModeError, "can't protect") :
			await self.start()
		self.assertFalse(self.elevated())
		self.assertTrue(any("isn't blocked there" in (check.text or "") for check in Checks.checks(self.guild)))

	async def test_a_failure_isnt_tried_every_minute(self) :
		await self.set_up()
		await self.pick(GENERAL)
		await self.strip(GENERAL)
		self.server.state.http.edit_channel = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		with self.assertLogs(level="WARNING") :
			await self.looked()
			await self.looked()
		self.assertEqual(self.server.state.http.edit_channel.await_count, 1)

	async def test_after_a_lock(self) :
		"""The lock puts back what it saved. The override is part of that."""
		await self.set_up()
		await self.pick(GENERAL)
		await self.settled(Lockdown.lock(self.guild, LOCK, [self.channel(GENERAL)], OWNER, summary="Lock"))
		await self.settled(Lockdown.unlock(self.guild, LOCK, [self.channel(GENERAL)], OWNER, summary="Unlock"))
		self.assertEqual(self.blocked(), {GENERAL})

	async def test_undo_of_another_change(self) :
		"""/permissions undo puts a channel back to before it was protected. Then it's protected again."""
		await self.set_up()
		channel = self.channel(GENERAL)
		await self.settled(PermissionWriter(self.guild, [change(channel, self.guild.default_role, Override(deny=1 << 6))],
		                                    SET, OWNER, "Set").start().wait())
		await self.pick(GENERAL)
		found = Undo.last(self.guild, OWNER)
		self.assertEqual(found.change.kind, SET, "protecting a channel is undone with /staffmode protect")
		await self.settled(found.writer.start().wait())
		await self.looked()
		self.assertEqual(self.blocked(), {GENERAL})

	async def test_a_restored_channel(self) :
		await self.set_up()
		await self.pick(GENERAL)
		snapshot = self.take()
		await self.delete(GENERAL)
		await self.restore(snapshot)
		new = self.one("general")
		self.assertFalse(new.permissions_for(Role.role(self.guild)).manage_channels)
		await self.looked()
		self.assertEqual(self.blocked(), {new.id})
		self.assertEqual([channel.id for channel in Protected.picked(self.guild)], [new.id])
		await self.unpick(new.id)
		self.assertEqual((self.blocked(), Settings.protected(GUILD)), (set(), set()))

	async def test_nothing_happens_when_staff_mode_is_off(self) :
		self.setting(ConfigMapping.STAFFMODE_PROTECTED, GENERAL)
		await self.looked()
		self.server.state.http.edit_channel.assert_not_called()


class TestTheCommand(ProtectedCase) :

	async def test_it(self) :
		await self.set_up()
		add, remove = (base.SimpleNamespace(value=value) for value in ("add", "remove"))
		self.assertIn("now protected", await self.staffmode("protect", add, self.channel(GENERAL)))
		self.assertIn(f"<#{GENERAL}>", await self.staffmode("status"))
		self.assertIn("not protected", await self.staffmode("protect", remove, self.channel(GENERAL)))
		self.assertIn("Only the server owner", await self.staffmode("protect", add, self.channel(GENERAL), user_id=ADMIN))


if __name__ == "__main__" :
	unittest.main()
