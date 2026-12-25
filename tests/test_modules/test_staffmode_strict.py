"""Tests for strict mode (classes/staffmode/StrictMode.py, views/staffmode/UndoDelete.py, runbook item 17-8).

A channel is hidden first and deleted a day later. Until then an undo brings back exactly the permissions it had. That
also holds across a restart, and when the undo and the deletion come at the same moment.
"""
import asyncio
import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from tests.test_modules import test_snapshots, test_staffmode_sessions as base
from classes.kernel import Scheduler
from classes.kernel.AccessControl import AccessControl
from classes.permissions import Overrides
from classes.permissions.Overrides import Override, Target, bits
from classes.safety import Lockdown, Panic, ServerSnapshots
from classes.safety.Lockdown import LOCK
from classes.staffmode import DeleteCap, Role, Settings, Setup, StrictMode
from classes.staffmode.Settings import StaffModeError
from database.transactions.StaffModeTransactions import StaffModeTransactions
from tests.test_modules.test_antinuke import SECOND
from tests.test_modules.test_permission_access import (ADMIN, CATEGORY, FORUM, GENERAL, GUILD, MOD, OTHER, OWNER, SYNCED,
                                                       VOICE)
from tests.test_modules.test_permission_writer import http_error
from tests.test_modules.test_staffmode_settings import APPROVER
from views.staffmode import UndoDelete
from views.staffmode.UndoDelete import UndoDeleteButton


class StrictCase(base.SessionCase, test_snapshots.SnapshotCase) :
	"""A premium server with strict mode on, and someone in staff mode."""

	def use(self, bot_permissions) :
		super().use(bot_permissions)
		self.server.state.http.delete_channel = AsyncMock(side_effect=self.gone)

	async def gone(self, channel_id, *, reason=None) :
		if channel := self.guild.get_channel(channel_id) :
			self.guild._remove_channel(channel)

	async def set_up(self, *requesters, approval=False) :
		self.premium()
		await super().set_up(*requesters, approval=approval)
		Setup.add_approver(self.owner, self.member(APPROVER))
		await self.settled(Setup.set_strict(self.owner, True))
		await self.start()
		self.before = self.server.get(GENERAL)

	def channel(self, channel_id) -> discord.abc.GuildChannel :
		return self.guild.get_channel(channel_id)

	async def hide(self, channel_id=GENERAL, by=MOD) -> str :
		return await self.settled(StrictMode.hide(self.member(by), self.channel(channel_id)))

	async def undo(self, by=OWNER, channel_id=GENERAL) -> str :
		return await self.settled(StrictMode.undo(self.guild, self.member(by), self.row(channel_id).id))

	def rows(self) :
		return StaffModeTransactions().hidden(GUILD)

	def row(self, channel_id=GENERAL) :
		return next(row for row in self.rows() if row.channel_id == channel_id)

	def visible(self, channel_id=GENERAL, user_id=OTHER) -> bool :
		return self.channel(channel_id).permissions_for(self.member(user_id)).view_channel


class TestHiding(StrictCase) :

	async def test_the_role_cant_delete_in_discord(self) :
		await self.set_up()
		self.assertTrue(self.elevated())
		self.assertFalse(Role.role(self.guild).permissions.value & bits("manage_channels", "manage_roles"))

	async def test_it_is_hidden_and_the_owner_hears_it(self) :
		await self.set_up()
		self.assertIn("is hidden, and deleted", await self.hide())
		self.assertFalse(self.visible())
		self.assertFalse(self.visible(user_id=MOD))
		self.assertTrue(self.channel(GENERAL).permissions_for(self.guild.me).view_channel)
		row, action = self.row(), Scheduler.pending(GUILD, StrictMode.DELETE_KIND)[0]
		self.assertEqual(row.delete_at - row.hidden_at, timedelta(hours=24))
		self.assertEqual((action.run_at, action.target_id), (row.delete_at, GENERAL))
		self.assertIn("is deleting the channel **general**", self.alert())
		view = self.alerts.call_args.args[2]()
		self.assertEqual([item.custom_id for item in view.children], [f"fm:staffmode:undo:{row.id}"])
		self.assertTrue(view.is_persistent())

	async def test_who_and_what_is_refused(self) :
		await self.set_up()
		for user_id in (OTHER, SECOND, ADMIN) :
			with self.assertRaisesRegex(StaffModeError, "need to be in staff mode") :
				await self.hide(by=user_id)
		with self.assertRaisesRegex(StaffModeError, "still channels in") :
			await self.hide(CATEGORY)
		await self.settled(Setup.protect(self.owner, self.channel(VOICE)))
		with self.assertRaisesRegex(StaffModeError, "is protected") :
			await self.hide(VOICE)
		Setup.set_channel(self.owner, self.channel(GENERAL))
		with self.assertRaisesRegex(StaffModeError, "is in use") :
			await self.hide()
		Setup.set_channel(self.owner, None)
		await self.settled(Lockdown.lock(self.guild, LOCK, [self.channel(GENERAL)], OWNER, summary="Lock"))
		with self.assertRaisesRegex(StaffModeError, "locked") :
			await self.hide()
		self.assertEqual(self.rows(), [])

	async def test_a_channel_they_cant_see(self) :
		await self.set_up()
		channel = self.channel(FORUM)
		channel._overwrites = []
		channel._fill_overwrites({"permission_overwrites" : Overrides.payload({
			Target.of(self.guild.default_role) : Override(deny=bits("view_channel")),
			Target.of(self.guild.me) : Override(allow=bits("view_channel"))})})
		with self.assertRaisesRegex(StaffModeError, "can't see") :
			await self.hide(FORUM)

	async def test_premium_only(self) :
		with self.assertRaisesRegex(StaffModeError, "premium") :
			await Setup.set_strict(self.owner, True)
		await self.set_up()
		with patch.object(AccessControl(), "premium", []) :
			with self.assertRaisesRegex(StaffModeError, "premium") :
				await self.hide()
			self.assertFalse(Settings.permissions(GUILD).manage_channels, "nobody gets more when premium ends")
		await self.settled(Setup.set_strict(self.owner, False))
		with self.assertRaisesRegex(StaffModeError, "is off here") :
			await self.hide()

	async def test_it_counts_for_the_cap(self) :
		await self.set_up()
		await self.hide(GENERAL)
		await self.hide(VOICE)
		with self.assertRaisesRegex(StaffModeError, "reached the limit") :
			await self.hide(FORUM)
		DeleteCap.reset()
		with self.assertRaisesRegex(StaffModeError, "reached the limit") :
			await self.hide(FORUM)
		self.assertTrue(self.elevated())
		self.later(minutes=11)
		await self.hide(FORUM)

	async def test_it_cant_be_hidden(self) :
		await self.set_up()
		self.server.errors[GENERAL] = http_error(403, discord.Forbidden)
		with self.assertRaisesRegex(StaffModeError, "couldn't hide") :
			await self.hide()
		self.assertEqual((self.rows(), Scheduler.pending(GUILD, StrictMode.DELETE_KIND)), ([], []))
		self.assertEqual(self.server.get(GENERAL), self.before)

	async def test_it_cant_be_saved(self) :
		await self.set_up()
		with patch.object(StaffModeTransactions, "commit", side_effect=base.DOWN), self.assertRaises(base.OperationalError) :
			await self.hide()
		self.assertTrue(self.visible())

	async def test_twice(self) :
		await self.set_up()
		channel = self.channel(GENERAL)
		await self.hide()
		with patch.object(discord.TextChannel, "permissions_for", return_value=discord.Permissions.all()), \
				self.assertRaisesRegex(StaffModeError, "already") :
			await self.settled(StrictMode.hide(self.member(MOD), channel))


class TestDeleting(StrictCase) :

	async def test_after_24_hours(self) :
		await self.set_up()
		await self.hide()
		self.later(hours=23, minutes=59)
		await self.looked()
		self.assertIsNotNone(self.channel(GENERAL))
		self.later(hours=24, minutes=1)
		await self.due(datetime.now(timezone.utc) + timedelta(hours=24, minutes=1))
		self.assertIsNone(self.channel(GENERAL))
		self.assertEqual(self.rows(), [])
		self.assertIn("I deleted the channel **general**", self.logged())
		self.assertTrue(any(GENERAL in snapshot.channels for snapshot in
		                    (ServerSnapshots.read(self.guild, row.id) for row in ServerSnapshots.for_server(self.guild)) if snapshot))

	async def test_after_a_restart(self) :
		await self.set_up()
		await self.hide()
		self.restart()
		self.later(hours=25)
		await self.settled(self.staff.check_after_a_start())
		self.assertIsNone(self.channel(GENERAL))

	async def test_it_waits_while_staff_mode_is_off_or_in_panic_mode(self) :
		await self.set_up()
		await self.hide()
		self.later(hours=25)
		with patch.object(Panic, "state", return_value=SimpleNamespace()) :
			await self.looked()
		await self.settled(Setup.switch(self.owner, False))
		await self.looked()
		self.assertIsNotNone(self.channel(GENERAL))
		await self.settled(Setup.switch(self.owner, True))
		await self.looked()
		self.assertIsNone(self.channel(GENERAL))

	async def test_someone_made_it_visible_again(self) :
		await self.set_up()
		await self.hide()
		self.channel(GENERAL)._overwrites = []
		self.later(hours=25)
		await self.looked()
		self.assertIsNotNone(self.channel(GENERAL))
		self.assertEqual(self.rows(), [])
		self.assertIn("made it visible again", self.logged())

	async def test_its_category_became_protected(self) :
		await self.set_up()
		before = self.server.get(SYNCED)
		await self.hide(SYNCED)
		with self.assertRaisesRegex(StaffModeError, "Undo that first") :
			await Setup.protect(self.owner, self.channel(SYNCED))
		await self.settled(Setup.protect(self.owner, self.channel(CATEGORY)))
		self.later(hours=25)
		await self.looked()
		self.assertEqual(self.rows(), [])
		now = self.server.get(SYNCED)
		self.assertTrue(now.pop(Target.of(Role.role(self.guild))).deny)
		self.assertEqual(now, before)

	async def test_discord_refuses(self) :
		await self.set_up()
		await self.hide()
		self.later(hours=25)
		self.server.state.http.delete_channel = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		with self.assertLogs(level="WARNING") :
			await self.looked()
			await self.looked()
		self.assertEqual(self.server.state.http.delete_channel.await_count, 1, "not every minute")
		self.assertEqual(self.row().state, "waiting")
		self.server.state.http.delete_channel = AsyncMock(side_effect=self.gone)
		self.later(hours=27)
		await self.looked()
		self.assertIsNone(self.channel(GENERAL))

	async def test_no_copy_no_deletion(self) :
		await self.set_up()
		await self.hide()
		self.later(hours=25)
		with patch.object(ServerSnapshots, "before_acting", return_value=None) :
			await self.looked()
		self.server.state.http.delete_channel.assert_not_called()

	async def test_stopped_halfway(self) :
		await self.set_up()
		await self.hide()
		StaffModeTransactions().move_hidden(self.row().id, "waiting", "deleting")
		self.restart()
		self.later(hours=25)
		await self.looked()
		await self.looked()
		self.assertIsNone(self.channel(GENERAL))

	async def test_someone_deleted_it_already(self) :
		await self.set_up()
		await self.hide()
		await self.gone(GENERAL)
		await self.looked()
		self.assertEqual((self.rows(), Scheduler.pending(GUILD, StrictMode.DELETE_KIND)), ([], []))


class TestUndoing(StrictCase) :

	async def test_the_owner_and_approvers(self) :
		await self.set_up()
		for by in (OWNER, APPROVER) :
			await self.hide()
			self.assertIn("is back", await self.undo(by))
			self.assertEqual(self.server.get(GENERAL), self.before)
			self.assertEqual((self.rows(), Scheduler.pending(GUILD, StrictMode.DELETE_KIND)), ([], []))
		self.later(hours=30)
		await self.looked()
		self.assertIsNotNone(self.channel(GENERAL))

	async def test_nobody_else(self) :
		await self.set_up()
		await self.hide()
		for by in (MOD, ADMIN, OTHER) :
			with self.assertRaisesRegex(StaffModeError, "Only the server owner and approvers") :
				await self.undo(by)

	async def test_after_a_restart_and_without_premium(self) :
		await self.set_up()
		await self.hide()
		self.restart()
		with patch.object(AccessControl(), "premium", []) :
			await self.undo()
		self.assertEqual(self.server.get(GENERAL), self.before)

	async def test_at_the_moment_of_deletion(self) :
		"""Only one of the two happens."""
		await self.set_up()
		await self.hide()
		self.later(hours=25)
		row = self.row()
		results = await self.settled(asyncio.gather(StrictMode.undo(self.guild, self.owner, row.id), StrictMode.sweep(self.guild),
		                                            return_exceptions=True))
		undone = isinstance(results[0], str)
		self.assertEqual(self.channel(GENERAL) is not None, undone)
		if undone :
			self.assertEqual(self.server.get(GENERAL), self.before)
		self.assertEqual(self.rows(), [])

	async def test_it_fails_and_is_finished_later(self) :
		await self.set_up()
		await self.hide()
		self.server.errors[GENERAL] = http_error(500)
		with self.assertRaisesRegex(StaffModeError, "won't be deleted") :
			await self.undo()
		self.server.errors.clear()
		self.later(hours=30)
		self.restart()
		await self.looked()
		self.assertEqual(self.server.get(GENERAL), self.before)
		self.assertEqual(self.rows(), [])

	async def test_the_cap_brings_it_back(self) :
		"""Two hidden, and then a webhook deleted: they are stopped, and nothing stays hidden."""
		await self.set_up()
		await self.hide(GENERAL)
		await self.hide(VOICE)
		await self.happens(discord.AuditLogAction.webhook_delete, by=MOD)
		self.assertFalse(self.elevated())
		self.assertEqual(self.rows(), [])
		self.assertEqual(self.server.get(GENERAL), self.before)

	async def test_so_does_anti_nuke(self) :
		await self.set_up()
		self.setting(base.ConfigMapping.ANTINUKE_ENABLED, "ENABLED")
		await self.hide()
		await self.happens(discord.AuditLogAction.bot_add, by=MOD)
		self.assertEqual(self.roles(MOD), set())
		self.assertEqual(self.server.get(GENERAL), self.before)


class TestTheScreens(StrictCase) :

	async def click(self, user_id, guild_id=None, row_id=None) -> str :
		client = MagicMock()
		client.get_guild = lambda i : self.guild if i == GUILD else None
		custom_id = f"fm:staffmode:undo:{row_id or self.row().id}"
		interaction = SimpleNamespace(client=client, guild_id=guild_id, user=SimpleNamespace(id=user_id),
		                              response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
		button = await UndoDeleteButton.from_custom_id(interaction, None, re.fullmatch(UndoDelete.TEMPLATE, custom_id))
		await button.callback(interaction)
		return interaction.followup.send.await_args.args[0]

	async def test_the_button(self) :
		await self.set_up()
		await self.hide()
		row_id = self.row().id
		self.assertIn("Only the server owner", await self.settled(self.click(MOD)))
		self.assertIn("no longer exists", await self.settled(self.click(OWNER, guild_id=77)))
		self.assertIn("is back", await self.settled(self.click(OWNER)))
		self.assertIn("isn't waiting", await self.settled(self.click(OWNER, row_id=row_id)))

	async def test_the_commands(self) :
		await self.set_up()
		self.assertIn("is hidden", await self.staffmode("delete", self.channel(GENERAL), user_id=MOD))
		undo = self.staff_command("undo")._params["channel"].autocomplete
		self.assertEqual([choice.name for choice in await undo(self.interaction(OWNER), "gen")], ["#general"])
		self.assertEqual(await undo(self.interaction(MOD), ""), [])
		self.assertIn("isn't waiting", await self.staffmode("undo", "no number"))
		self.assertIn("is back", await self.staffmode("undo", str(self.row().id)))
		self.assertIn("Strict mode is off", await self.staffmode("strict", SimpleNamespace(value="off")))


if __name__ == "__main__" :
	unittest.main()
