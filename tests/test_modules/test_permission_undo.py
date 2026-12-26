"""Tests for undoing a permission change (classes/permissions/Undo.py, /permissions undo, overhaul item 14-5).

Undo puts every affected override back exactly, goes through the writer with a preview, a record and a log entry, and
isn't offered after 7 days.
"""
import unittest
from datetime import datetime, timedelta, timezone

import discord

from database.database import PermissionChanges
from tests.test_modules import test_permission_access as base
from classes.kernel.Queue import Queue
from classes.permissions import Undo, Writer
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target
from classes.safety import Snapshots
from database.transactions.PermissionChangeTransactions import PermissionChangeTransactions
from tests.test_modules.test_permission_access import (ADMIN, BASE, CATEGORY, FORUM, GENERAL, GUILD, MEMBERS, MOD,
                                                       MOD_ROLE, SEND, STAFF as PERSON, SYNCED, VIEW, VOICE)

ALL, MODS, SOME, ONE = Target(ROLE, GUILD), Target(ROLE, MOD_ROLE), Target(ROLE, MEMBERS), Target(MEMBER, PERSON)
UNKNOWN = base.writer_tests.UNKNOWN


class TestUndo(base.CommandTestCase) :

	async def change(self, *channels, after=Override(deny=SEND), kind=Writer.SET, target=ALL) -> int :
		"""Makes a change through the writer and returns its id."""
		job = self.writer(*channels, after=after, kind=kind, target=target).start()
		await self.finish(job)
		return job.outcome.change_id

	def change_row(self, change_id) -> PermissionChanges :
		return PermissionChangeTransactions().get(GUILD, change_id)

	def newest(self) -> PermissionChanges :
		with PermissionChangeTransactions().createsession() as session :
			return session.query(PermissionChanges).order_by(PermissionChanges.id.desc()).first()

	async def undo(self, user_id=ADMIN) -> str :
		return await self.confirmed(await self.run_command("undo", user_id=user_id), user_id)

	async def test_every_override_exactly_as_it_was(self) :
		self.use(BASE | UNKNOWN)
		before = {ALL : Override(allow=SEND), ONE : Override(deny=VIEW), MODS : Override(allow=UNKNOWN)}
		self.server.set(GENERAL, before)
		self.server.set(CATEGORY, {SOME : Override(allow=SEND)})
		self.server.set(SYNCED, {SOME : Override(allow=SEND)})
		await self.confirmed(await self.run_command("copy", FORUM, GENERAL, CATEGORY, replace=True))
		self.assertEqual([self.server.get(i) for i in (GENERAL, CATEGORY, SYNCED)], [{}, {}, {}])
		first = self.newest()
		text = await self.undo()
		self.assertEqual(self.server.get(GENERAL), before)
		self.assertEqual(self.server.get(CATEGORY), {SOME : Override(allow=SEND)})
		self.assertTrue(self.server.channel(SYNCED).permissions_synced)
		self.assertEqual(text, "Undid \"Copied the permissions of #help\": 3 of 3 channels changed.")
		self.assertIsNotNone(self.change_row(first.id).undone_at)

	async def test_recorded_and_logged_like_any_change(self) :
		await self.change(GENERAL)
		self.log.reset_mock()
		interaction = await self.run_command("undo")
		self.assertIn(f"Made by <@{PERSON}>", interaction.replies[0])
		self.assertIn("neutral Send Messages", interaction.replies[0])
		await self.confirmed(interaction)
		row = self.newest()
		self.assertEqual((row.kind, row.run_by), ("undo", ADMIN))
		self.assertEqual(Snapshots.read(GUILD, row.snapshot_id).overrides(GENERAL), {ALL : Override(deny=SEND)})
		self.assertIn(f"<@{ADMIN}> changed channel permissions. Undid", self.log.call_args.args[2].text)

	async def test_again_goes_one_further_back(self) :
		await self.change(GENERAL)
		await self.change(GENERAL, target=SOME)
		await self.change(VOICE)
		await self.undo()
		self.assertEqual((self.server.get(VOICE), len(self.server.get(GENERAL))), ({}, 2))
		await self.undo()
		self.assertEqual(self.server.get(GENERAL), {ALL : Override(deny=SEND)})
		await self.undo()
		self.assertEqual(self.server.get(GENERAL), {})
		self.assertIn("no permission change", (await self.run_command("undo")).replies[0])

	async def test_not_after_seven_days(self) :
		change_id = await self.change(GENERAL)
		for age, offered in ((timedelta(days=6, hours=23), True), (timedelta(days=7, minutes=1), False)) :
			with PermissionChangeTransactions().createsession() as session :
				session.get(PermissionChanges, change_id).created_at = datetime.now(timezone.utc) - age
				session.commit()
			self.assertEqual((await self.run_command("undo")).confirm is not None, offered)

	async def test_locks_and_panic_mode_restore_themselves(self) :
		await self.change(GENERAL)
		for kind in (Writer.LOCK, Writer.PANIC) :
			await self.change(VOICE, kind=kind, target=SOME if kind == Writer.LOCK else MODS)
		await self.undo()
		self.assertEqual(self.server.get(GENERAL), {})
		self.assertEqual(len(self.server.get(VOICE)), 2)

	async def test_a_change_that_stopped_halfway(self) :
		self.writer(GENERAL, VOICE).start()
		await Queue().start()
		self.assertIn("still being made", (await self.run_command("undo")).replies[0])
		for task in Queue().get_queue_items() :  # a restart empties the queue and the memory
			task.close()
		Queue().clear()
		Writer._running.clear()
		self.assertEqual(self.server.get(GENERAL), {ALL : Override(deny=SEND)})
		self.assertIn("Undid \"Read-only\": 1 of 1", await self.undo())
		self.assertEqual(self.server.get(GENERAL), {})

	async def test_a_channel_that_fails_can_be_undone_again(self) :
		change_id = await self.change(GENERAL, VOICE)
		self.server.errors = {VOICE : base.writer_tests.http_error(500)}
		self.assertIn("1 of 2 channels changed", await self.undo())
		self.assertIsNone(self.change_row(change_id).undone_at)
		self.server.errors = {}
		self.assertIn("1 of 1 channel changed", await self.undo())
		self.assertEqual(self.server.get(VOICE), {})
		self.assertIsNotNone(self.change_row(change_id).undone_at)

	async def test_deleted_channels_and_roles(self) :
		self.server.set(GENERAL, {Target(ROLE, 777) : Override(deny=SEND)})  # a role that was deleted since
		await self.change(GENERAL, VOICE)
		self.guild._remove_channel(self.server.channel(VOICE))
		self.server.set(GENERAL, {ALL : Override(deny=SEND)})
		self.assertIn("1 of 1", await self.undo())
		self.assertEqual(self.server.get(GENERAL), {})

	async def test_a_change_put_back_by_hand_is_skipped(self) :
		await self.change(GENERAL)
		await self.change(VOICE)
		self.server.set(VOICE, {})
		await self.undo()
		self.assertEqual(self.server.get(GENERAL), {})

	async def test_only_this_servers_changes(self) :
		other = PermissionChangeTransactions()
		await self.change(GENERAL)
		self.assertEqual(other.undoable(GUILD + 1, 7, Undo.CAN_BE_UNDONE), [])

	async def test_staff_need_the_channels(self) :
		await self.change(VOICE, target=SOME, after=Override(allow=SEND))
		self.staff_group(channels=str(GENERAL))
		self.assertIn("can't change permissions", (await self.run_command("undo", user_id=MOD)).replies[0])
		self.staff_group()
		await self.undo(MOD)
		self.assertEqual(self.server.get(VOICE), {})

	async def test_the_undo_itself_can_be_cancelled(self) :
		change_id = await self.change(GENERAL)
		await self.press((await self.run_command("undo")).confirm, "Cancel")
		self.assertIsNone(self.change_row(change_id).undone_at)
		self.assertEqual(self.server.get(GENERAL), {ALL : Override(deny=SEND)})

	async def test_the_bot_lost_its_access(self) :
		await self.change(GENERAL)
		self.server.set(GENERAL, {ALL : Override(deny=SEND | VIEW)})
		with base.patch.object(Writer.PermissionNotice, "respond", base.AsyncMock()) as respond :
			interaction = await self.run_command("undo")
		self.assertIsNone(interaction.confirm)
		respond.assert_awaited_once()


if __name__ == "__main__" :
	unittest.main()
