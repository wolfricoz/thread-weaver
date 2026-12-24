"""Tests for the delete cap (classes/staffmode/DeleteCap.py, runbook item 17-5).

One deletion too many ends the staff mode through the fastlane, and brings back what that person deleted. With anti-nuke
off, with a trusted member, after a restart, and next to anti-nuke's own response.
"""
import asyncio
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import discord
from discord import AuditLogAction

from tests.test_modules import test_snapshots, test_staffmode_sessions as base
from classes.kernel.Queue import Queue
from classes.permissions.Overrides import bits
from classes.safety import AntiNuke, ChannelRestore
from classes.staffmode import DeleteCap, Sessions, Settings, Setup
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_antinuke import SECOND
from tests.test_modules.test_permission_access import (ADMINS, CATEGORY, FORUM, GENERAL, GUILD, MEMBERS, MOD, MOD_ROLE,
                                                       OTHER, OWNER, SYNCED, VOICE)
from tests.test_modules.test_permission_writer import BOT, http_error

DELETE, ROLE, WEBHOOK = AuditLogAction.channel_delete, AuditLogAction.role_delete, AuditLogAction.webhook_delete


class CapCase(base.SessionCase, test_snapshots.SnapshotCase) :
	"""Staff mode on a server where channels are deleted and made again."""

	def setUp(self) :
		super().setUp()
		DeleteCap.reset()
		self.addCleanup(DeleteCap.reset)
		patcher = patch.object(DeleteCap, "SETTLE", 0)
		patcher.start()
		self.addCleanup(patcher.stop)

	def restart(self) :
		super().restart()
		DeleteCap.reset()

	async def deletes(self, *channel_ids, by=MOD) :
		"""Someone deletes these channels, one after the other, and everything it sets off is done."""
		await self.delete(*channel_ids)
		for channel_id in channel_ids :
			await self.happens(DELETE, target=channel_id, by=by)

	def names(self) -> set[str] :
		return {channel.name for channel in self.guild.channels}

	def told(self) -> str :
		return "\n".join(call.args[1] for call in self.alerts.call_args_list)


class TestTheCap(CapCase) :

	async def test_one_too_many_ends_it_and_brings_the_channels_back(self) :
		await self.set_up()
		before = self.names()
		overrides = self.server.get(GENERAL)
		await self.start()
		await self.deletes(GENERAL, VOICE)
		self.assertTrue(self.elevated())
		self.alerts.assert_not_called()
		await self.deletes(FORUM)
		self.assertFalse(self.elevated())
		self.assertEqual((self.session().status, self.session().ended_by), ("revoked", None))
		self.assertEqual(self.names(), before)
		self.assertEqual(base.Role.Overrides.read(self.one("general")), overrides)
		self.assertIn("deleted 3 channels within 10 minutes, more than the 2 you allow", self.told())
		self.assertIn("Restored 3 channels", self.told())
		self.assertIn("deleted more than 2", self.logged())

	async def test_the_role_goes_first_and_through_the_fastlane(self) :
		await self.set_up()
		await self.start()
		order = []
		self.server.state.http.remove_role = AsyncMock(side_effect=lambda *a, **k : order.append("role"))
		self.alerts.side_effect = lambda *a, **k : order.append("alert")

		async def create(*args, **kwargs) :
			order.append("channel")
			return await self.create(*args, **kwargs)

		self.server.state.http.create_channel.side_effect = create
		with patch.object(Queue, "add", side_effect=lambda task, priority=1 : task.close()) as queue :
			await self.deletes(GENERAL, VOICE, FORUM)
		self.assertEqual(order, ["role", "alert", *["channel"] * 3, "alert"])
		self.assertTrue(queue.called, "only the message to the member waits in the queue")

	async def test_roles_and_webhooks_count(self) :
		await self.set_up()
		for user_id, actions in ((MOD, (ROLE, WEBHOOK, ROLE)), (SECOND, (WEBHOOK, WEBHOOK, WEBHOOK))) :
			await self.start(user_id, minutes=15)
			await self.happens(*actions[:2], by=user_id)
			self.assertTrue(self.elevated(user_id))
			await self.happens(actions[2], by=user_id)
			self.assertFalse(self.elevated(user_id))
		self.assertIn("3 webhooks", self.told())
		self.assertEqual(self.created, [])

	async def test_what_doesnt_count(self) :
		await self.set_up()
		await self.start()
		await self.happens(*[DELETE] * 5, by=BOT)
		await self.happens(*[DELETE] * 5, by=SECOND)  # not in staff mode
		await self.happens(*[AuditLogAction.channel_create, AuditLogAction.message_delete] * 5, by=MOD)
		self.assertTrue(self.elevated())
		self.alerts.assert_not_called()

	async def test_old_ones_stop_counting(self) :
		await self.set_up()
		await self.start()
		await self.happens(DELETE, DELETE, by=MOD)
		self.later(minutes=11)
		await self.happens(DELETE, DELETE, by=MOD)
		self.assertTrue(self.elevated())
		await self.happens(DELETE, by=MOD)
		self.assertFalse(self.elevated())

	async def test_the_owners_numbers(self) :
		await self.set_up()
		Setup.set_cap(self.owner, 1, 60)
		await self.start()
		await self.happens(DELETE, by=MOD)
		self.later(minutes=50)
		await self.happens(DELETE, by=MOD)
		self.assertFalse(self.elevated())

	async def test_a_cap_of_zero_in_the_database(self) :
		await self.set_up()
		self.setting(ConfigMapping.STAFFMODE_CAP, 0)
		await self.start()
		await self.happens(DELETE, DELETE, DELETE, by=MOD)
		self.assertFalse(self.elevated())

	async def test_it_counts_across_a_restart_and_a_new_session(self) :
		await self.set_up()
		for between in (self.restart, None) :
			await self.start(minutes=15)
			await self.happens(DELETE, DELETE, by=MOD)
			if between :
				between()
			else :
				await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
				await self.start(minutes=15)
			await self.happens(DELETE, by=MOD)
			self.assertFalse(self.elevated())
			self.later(hours=1)
			DeleteCap.reset()

	async def test_starting_again_right_after_it(self) :
		"""Without approval someone can be back at once. The first deletion then ends it again."""
		await self.set_up()
		await self.start()
		await self.deletes(GENERAL, VOICE, FORUM)
		await self.start()
		self.assertTrue(self.elevated())
		await self.deletes(SYNCED)
		self.assertFalse(self.elevated())
		self.assertTrue(self.named("synced"))

	async def test_what_goes_in_the_last_moment_comes_back_too(self) :
		await self.set_up()
		before = self.names()
		await self.start()
		await self.delete(GENERAL, VOICE, FORUM, CATEGORY, SYNCED)
		await self.happens(*[self.entry(DELETE, target=channel_id, by=MOD) for channel_id in
		                     (GENERAL, VOICE, FORUM, CATEGORY, SYNCED)])
		self.assertEqual(self.names(), before)
		self.assertEqual(self.one("synced").category_id, self.one("Area").id)

	async def test_only_their_own_deletions_come_back(self) :
		await self.set_up()
		await self.start()
		await self.deletes(GENERAL, by=OWNER)
		await self.deletes(VOICE, FORUM, SYNCED)
		self.assertEqual(self.named("general"), [])
		self.assertTrue(self.named("Voice"))

	async def test_a_channel_made_after_the_start(self) :
		await self.set_up()
		await self.start()
		self.server.add(discord.TextChannel, 555, "new-one", 0)
		await self.deletes(555, GENERAL, VOICE)
		self.assertTrue(self.named("new-one"))

	async def test_a_failing_restore_is_told(self) :
		await self.set_up()
		await self.start()
		self.server.state.http.create_channel = AsyncMock(side_effect=http_error(403, discord.Forbidden))
		with self.assertLogs(level="WARNING") :
			await self.deletes(GENERAL, VOICE, FORUM)
		self.assertFalse(self.elevated())
		self.assertIn("couldn't be restored", self.told())
		self.assertIsNotNone(self.alerts.call_args.args[2], "with a button to try again")

	async def test_other_roles_with_the_same_power(self) :
		await self.set_up()
		self.server.add_member(MOD, [MOD_ROLE, ADMINS])
		await self.start()
		await self.deletes(GENERAL, VOICE, FORUM)
		self.assertIn("still have staff permissions through **Admins**", self.told())


class TestNextToAntiNuke(CapCase) :

	async def set_up(self, *args, **kwargs) :
		await super().set_up(*args, **kwargs)
		self.setting(ConfigMapping.ANTINUKE_ENABLED, "ENABLED")

	async def test_both_respond_to_the_same_attack(self) :
		await self.set_up()
		before = self.names()
		await self.start()
		await self.deletes(GENERAL, VOICE, FORUM)
		self.assertEqual(self.roles(MOD), set())
		self.assertEqual(self.names(), before)
		self.assertEqual(len(self.guild.channels), len(before), "nothing came back twice")
		self.assertEqual(self.session().status, "revoked")
		self.assertEqual(AntiNukeTransactions().quarantined(GUILD, MOD).roles, str(MOD_ROLE))

	async def test_anti_nuke_was_first(self) :
		"""For something the cap doesn't count. Their roles come back without staff mode."""
		await self.set_up()
		await self.start()
		await self.happens(AuditLogAction.bot_add, by=MOD)
		self.assertEqual(self.session().end_reason, "anti-nuke stepped in")
		self.assertIn("in staff mode", self.told())
		await self.settled(AntiNuke.restore(self.guild, MOD, self.owner))
		self.assertEqual(self.roles(MOD), {MOD_ROLE})

	async def test_a_trusted_member_has_the_cap_too(self) :
		await self.set_up()
		AntiNuke.trust(self.owner, self.member(MOD))
		await self.start()
		await self.deletes(GENERAL, VOICE, FORUM)
		self.assertFalse(self.elevated())
		self.assertEqual(self.roles(MOD), {MOD_ROLE}, "only staff mode is taken")

	async def test_the_bots_own_role_changes_arent_an_attack(self) :
		await self.set_up()
		await self.start()
		role = base.Role.role(self.guild)
		await self.happens(self.entry(AuditLogAction.member_role_update, target=MOD, by=BOT, *[
			{"key" : "$add", "new_value" : [{"id" : str(role.id), "name" : role.name}]}]))
		self.alerts.assert_not_called()
		self.assertTrue(self.elevated())


if __name__ == "__main__" :
	unittest.main()
