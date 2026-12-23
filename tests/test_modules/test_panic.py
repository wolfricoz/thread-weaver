"""Tests for locks and panic mode (classes/safety/Lockdown.py, Panic.py, /panic, overhaul item 03-9).

On locks every channel; off puts back exactly what was saved, also after a restart halfway, after running it twice, and
when a raid locked the same channel. What can't be saved isn't touched. The server is made of real discord.py objects
(see test_permission_writer.py); the call to Discord is faked, and passes a category's change on to its synced channels.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy.exc import OperationalError

from tests.test_modules import test_permission_access as base
from classes.kernel import Modules, Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.permissions import Overrides, Templates, Writer
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits
from classes.safety import Alerts, Background, Lockdown, Panic
from classes.safety.Lockdown import LOCK, LockdownError, PANIC, RAID
from classes.safety.Protected import why_not_off
from database.database import ChannelSnapshots, Lockdowns, LockdownSnapshots, PermissionChanges
from database.exceptions.CommitError import CommitError
from database.transactions.LockdownTransactions import LockdownTransactions
from modules.Safety import SafetyCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_permission_access import (ADMIN, BASE, CATEGORY, FORUM, GENERAL, GUILD, MEMBERS, MOD,
                                                       MOD_ROLE, OTHER, OWNER, SEND, STAFF as PERSON, SYNCED, VIEW, VOICE)

ALL, MODS, SOME, ONE = Target(ROLE, GUILD), Target(ROLE, MOD_ROLE), Target(ROLE, MEMBERS), Target(MEMBER, PERSON)
UNKNOWN = base.writer_tests.UNKNOWN
TALK = bits("speak")
CHANNELS = (CATEGORY, SYNCED, GENERAL, VOICE, FORUM)
FULL = BASE | bits("speak", "stream", "add_reactions", "create_public_threads", "create_private_threads",
                   "send_messages_in_threads", "manage_guild")
DOWN = OperationalError("INSERT", {}, Exception("down"))
# What every channel looks like before a lock: all different, and one with a permission this discord.py doesn't know.
BEFORE = {
	CATEGORY : {SOME : Override(allow=SEND)},
	SYNCED   : {SOME : Override(allow=SEND)},
	GENERAL  : {ALL : Override(allow=SEND), ONE : Override(allow=SEND | UNKNOWN, deny=bits("add_reactions"))},
	VOICE    : {SOME : Override(allow=TALK), MODS : Override(allow=TALK)},
	FORUM    : {},
}


class SafetyCase(base.CommandTestCase) :
	"""The permission tests' server with invites, alerts that are remembered, and the fastlane."""

	def setUp(self) :
		super().setUp()
		self.use(FULL | UNKNOWN)
		ConfigData().add_key(GUILD, Modules.get(Modules.SAFETY).key, "ENABLED")  # saving a setting reads all of them again
		for target, name, value in ((Lockdown, "SETTLE", 0), (Alerts, "send", MagicMock())) :
			patcher = patch.object(target, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.alerts = Alerts.send
		self.cog = SafetyCommands(SimpleNamespace(guilds=[self.guild], get_guild=lambda i : self.guild))
		self.addCleanup(Scheduler._handlers.pop, Panic.END, None)

	def use(self, bot_permissions) :
		super().use(bot_permissions)
		self.guild.unavailable = False
		self.guild.features = ["COMMUNITY"]
		self.guild.owner_id = OWNER
		self.invites = []  # every change of the invites, in order
		self.server.state.http.edit_guild = AsyncMock(side_effect=self.edit_guild)
		self.server.state._get_guild = lambda i : self.guild
		for channel_id, overrides in BEFORE.items() :
			self.server.set(channel_id, overrides)

	async def edit_guild(self, _guild_id, *, reason=None, features, **_) :
		self.invites.append("paused" if Lockdown.INVITES_DISABLED in features else "open")
		self.guild.features = features
		return {"id" : GUILD, "name" : "Test", "features" : features}

	def state(self) -> dict :
		return {channel_id : self.server.get(channel_id) for channel_id in CHANNELS
		        if self.guild.get_channel(channel_id)}

	def allowed(self, user_id, channel_id) -> discord.Permissions :
		return self.server.channel(channel_id).permissions_for(self.member(user_id))

	def assert_locked(self, *channels) :
		for channel_id in channels :
			with self.subTest(channel=channel_id) :
				held = self.allowed(OTHER, channel_id)
				self.assertFalse(held.send_messages or held.add_reactions or held.create_public_threads)
				self.assertTrue(held.view_channel)

	def assert_as_before(self) :
		self.assertEqual(self.state(), {channel_id : BEFORE[channel_id] for channel_id in self.state()})
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def settled(self, *work) :
		"""Runs something with the queue going, as the bot does."""
		async def all_of_it() :
			results = await asyncio.gather(*work)
			return results[0]

		task = self.loop_task(all_of_it())
		while not task.done() or Background._tasks or not Queue().empty() :
			await Queue().start()
			await asyncio.sleep(0)
		return await task

	def forget(self) :
		"""A restart: what was in memory is gone."""
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		Writer._running.clear()
		Writer._jobs.clear()


class TestPanic(SafetyCase) :

	async def test_on_locks_every_channel_and_off_restores_exactly(self) :
		text = await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIn("5 of 5 channels changed", text)
		self.assert_locked(*CHANNELS)
		self.assertFalse(self.allowed(OTHER, VOICE).speak)
		self.assertTrue(self.guild.me.guild_permissions.send_messages and self.allowed(1, GENERAL).send_messages)
		self.assertEqual(self.guild.features.count(Lockdown.INVITES_DISABLED), 1)
		self.assertEqual(Panic.state(GUILD).state, Lockdown.ON)
		self.assertIn("5 of 5", await self.settled(Panic.off(self.guild, ADMIN)))
		self.assert_as_before()
		self.assertEqual((self.guild.features, self.invites), (["COMMUNITY"], ["paused", "open"]))
		self.assertIsNone(Panic.state(GUILD))
		self.assertIsNone(await self.settled(Panic.off(self.guild, ADMIN)))

	async def test_twice_does_not_overwrite_what_was_saved(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		new = self.server.add(discord.TextChannel, 500, "new", 0)
		await self.settled(Panic.on(self.guild, ADMIN), Panic.on(self.guild, cause=Lockdown.ANTI_NUKE))
		self.assertFalse(new.permissions_for(self.member(OTHER)).send_messages, "a channel made meanwhile is locked too")
		self.assertEqual(self.rows(LockdownSnapshots), 6)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()
		self.assertEqual(self.server.get(500), {})
		self.assertEqual(self.guild.features, ["COMMUNITY"])

	async def test_a_channel_opened_by_hand_is_locked_again_and_restored(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.server.set(GENERAL, {ALL : Override(allow=SEND | TALK)})
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assert_locked(GENERAL)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_off_waits_for_on(self) :
		await self.settled(Panic.on(self.guild, ADMIN), Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_through_the_fastlane(self) :
		"""It works while the queue is stuck."""
		Queue().task_finished = False
		await asyncio.wait_for(Panic.on(self.guild, ADMIN), 5)
		self.assert_locked(*CHANNELS)
		Queue().task_finished = True

	async def test_logged_and_the_owner_hears_it(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assertTrue(any("Panic mode switched on** by <@3>" in call.args[2].text for call in self.log.call_args_list))
		self.assertTrue(self.alerts.call_args.kwargs["owner"])
		await self.settled(Panic.off(self.guild))
		self.assertIn("has ended", self.alerts.call_args.args[1])
		row = Writer.PermissionChangeTransactions().get(GUILD, 1)
		self.assertEqual((row.kind, row.run_by), ("panic", ADMIN))

	async def test_deleted_channels_and_roles(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.guild._remove_channel(self.server.channel(GENERAL))
		self.guild._remove_role(MEMBERS)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual((self.server.get(VOICE), self.server.get(SYNCED)), ({MODS : Override(allow=TALK)}, {}))
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_a_channel_that_looked_like_its_locked_category(self) :
		"""Restoring the category must not open it: Discord passes the change on to channels that look the same."""
		twin = self.server.add(discord.VoiceChannel, 501, "twin", 2, parent=CATEGORY)
		change = Templates.plan(self.guild, Templates.READ_ONLY, [self.server.channel(CATEGORY)])
		locked = {item.target : item.after for item in change if item.after}
		self.server.set(twin.id, locked)
		await self.settled(Panic.on(self.guild, ADMIN))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual(self.server.get(twin.id), locked)
		self.assert_as_before()


class TestWhenThingsGoWrong(SafetyCase) :

	async def test_nothing_is_locked_that_cannot_be_saved(self) :
		with patch.object(LockdownTransactions, "hold", side_effect=DOWN), self.assertLogs(level="ERROR") :
			text = await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIn("no channel was locked", text)
		self.assertEqual(self.state(), BEFORE)
		with patch.object(LockdownTransactions, "begin", side_effect=DOWN), self.assertLogs(level="ERROR"), \
				self.assertRaises(LockdownError) :
			await self.settled(Panic.on(self.guild, ADMIN))
		with patch.object(Writer.Snapshots, "take", side_effect=CommitError()) :
			await self.settled(Panic.on(self.guild, ADMIN))
		self.assertEqual((self.state(), self.rows(LockdownSnapshots)), (BEFORE, 0))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual(self.guild.features, ["COMMUNITY"])

	async def test_a_channel_that_fails_is_tried_again(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.server.errors = {VOICE : base.writer_tests.http_error(403, discord.Forbidden)}
		self.assertIn("run `/panic off` again", await self.settled(Panic.off(self.guild, ADMIN)))
		self.assertEqual((Panic.state(GUILD).state, self.rows(LockdownSnapshots)), (Lockdown.ENDING, 1))
		self.assertEqual(self.server.get(GENERAL), BEFORE[GENERAL])
		self.server.errors = {}
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_on_again_while_it_is_still_ending(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.server.errors = {VOICE : base.writer_tests.http_error(500)}
		await self.settled(Panic.off(self.guild, ADMIN))
		self.server.errors = {}
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assert_locked(*CHANNELS)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_permissions_the_bot_lacks_are_left_out(self) :
		self.use(FULL & ~bits("stream", "create_private_threads"))
		self.server.set(GENERAL, {})
		text = await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIn("Members can still do this", text)
		self.assertIn("Create Private Threads", text)
		self.assert_locked(*CHANNELS)

	async def test_channels_the_bot_cannot_change_are_skipped(self) :
		self.server.set(VOICE, {ALL : Override(deny=bits("connect"))})
		text = await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIn("#Voice", text)
		self.assert_locked(CATEGORY, SYNCED, GENERAL, FORUM)
		self.assertNotIn(VOICE, [row.channel_id for row in LockdownTransactions().channels(GUILD)])

	async def test_without_manage_server_only_the_channels_are_locked(self) :
		self.use(FULL & ~bits("manage_guild") | UNKNOWN)
		self.assertIn("Manage Server", await self.settled(Panic.on(self.guild, ADMIN)))
		self.assert_locked(*CHANNELS)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()
		self.assertEqual(self.invites, [])

	async def test_invites_paused_by_staff_stay_paused(self) :
		self.guild.features = [Lockdown.INVITES_DISABLED]
		await self.settled(Panic.on(self.guild, ADMIN))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual((self.invites, self.guild.features), ([], [Lockdown.INVITES_DISABLED]))

	async def test_invites_that_cannot_be_resumed(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.server.state.http.edit_guild.side_effect = base.writer_tests.http_error(500)
		self.assertIn("still paused", await self.settled(Panic.off(self.guild, ADMIN)))
		self.server.state.http.edit_guild.side_effect = self.edit_guild
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual(self.guild.features, ["COMMUNITY"])
		self.assertIsNone(Panic.state(GUILD))

	async def test_during_an_outage_nothing_is_forgotten(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.guild.unavailable = True
		with self.assertRaises(LockdownError) :
			await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual(self.rows(LockdownSnapshots), 5)


class TestRestart(SafetyCase) :

	async def halfway(self, work, writes=2) :
		"""Runs it until Discord made this many channel changes, then stops the bot."""
		original, made = self.server.state.http.edit_channel.side_effect, []

		async def edit(*args, **kwargs) :
			if len(made) >= writes :
				await asyncio.Event().wait()
			made.append(args)
			return await original(*args, **kwargs)

		self.server.state.http.edit_channel.side_effect = edit
		async def queue() :
			while True :
				await Queue().start()
				await asyncio.sleep(0)

		task, pump = self.loop_task(work), self.loop_task(queue())
		for _ in range(200) :
			await asyncio.sleep(0)
		running = [*Queue().fastlane_running, pump]
		self.assertFalse(task.done())
		self.server.state.http.edit_channel.side_effect = AsyncMock(side_effect=RuntimeError("the bot is gone"))
		with patch.object(LockdownTransactions, "commit", side_effect=DOWN), \
				patch.object(Writer.PermissionChangeTransactions, "set_summary"), patch("logging.error") :
			for running_task in (task, *running) :
				running_task.cancel()
			await asyncio.gather(task, *running, return_exceptions=True)
		self.forget()
		self.server.state.http.edit_channel.side_effect = original

	async def restart(self) :
		self.cog._resumed.clear()
		await self.settled(self.cog.finish_what_a_restart_interrupted())

	async def test_halfway_locking(self) :
		await self.halfway(Panic.on(self.guild, ADMIN))
		self.assertEqual(Panic.state(GUILD).state, Lockdown.STARTING)
		self.assertNotEqual(self.state(), BEFORE)
		await self.restart()
		self.assert_locked(*CHANNELS)
		self.assertEqual(Panic.state(GUILD).state, Lockdown.ON)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()
		self.assertEqual(self.guild.features, ["COMMUNITY"])

	async def test_halfway_restoring(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		await self.halfway(Panic.off(self.guild, ADMIN))
		self.assertEqual((Panic.state(GUILD).state, self.rows(LockdownSnapshots)), (Lockdown.ENDING, 5))
		await self.restart()
		self.assert_as_before()
		self.assertIsNone(Panic.state(GUILD))

	async def test_nothing_changes_when_it_was_done(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.server.set(GENERAL, {ALL : Override(allow=SEND)})  # opened by staff, on purpose
		self.forget()
		await self.restart()
		self.assertTrue(self.allowed(OTHER, GENERAL).send_messages)
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_a_server_that_is_down_at_the_start(self) :
		Panic.set_maximum(GUILD, 2)
		await self.halfway(Panic.on(self.guild, ADMIN))
		self.guild.unavailable = True
		await self.restart()
		self.assertEqual((Panic.state(GUILD).state, Panic.ends_at(GUILD)), (Lockdown.STARTING, None))
		self.guild.unavailable = False
		with patch.object(Lockdown, "resume", side_effect=LockdownError("down again")), self.assertLogs(level="ERROR") :
			await self.settled(self.cog.finish_it_after_an_outage(self.guild))
		await self.settled(self.cog.finish_it_after_an_outage(self.guild))
		self.assert_locked(*CHANNELS)
		self.assertEqual(Panic.state(GUILD).state, Lockdown.ON)
		self.assertIsNotNone(Panic.ends_at(GUILD))
		with patch.object(Lockdown, "resume") as again :
			await self.settled(self.cog.finish_it_after_an_outage(self.guild))
			await self.settled(self.cog.finish_what_a_restart_interrupted())
		again.assert_not_called()
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_nothing_is_resumed_before_the_bot_is_ready(self) :
		with patch.object(Lockdown, "resume") as resumed :
			await self.cog.finish_it_after_an_outage(self.guild)
		resumed.assert_not_called()

	async def test_channel_locks(self) :
		channel = self.server.channel(GENERAL)
		await self.halfway(Lockdown.lock(self.guild, LOCK, [self.server.channel(CATEGORY), channel], ADMIN, summary="Lock"), 1)
		await self.restart()
		self.assert_locked(CATEGORY, SYNCED, GENERAL)
		await self.halfway(Lockdown.unlock(self.guild, LOCK, None, ADMIN, summary="Unlock"), 1)
		await self.restart()
		self.assert_as_before()


class TestOverlap(SafetyCase) :

	async def test_a_channel_opens_when_the_last_reason_ends(self) :
		channel = [self.server.channel(GENERAL), self.server.channel(VOICE)]
		for first, last in ((RAID, PANIC), (PANIC, RAID)) :
			with self.subTest(first=first) :
				await self.settled(Lockdown.start(self.guild, RAID, channel, cause=Lockdown.RAID_DETECTION, summary="Raid"))
				await self.settled(Panic.on(self.guild, ADMIN))
				await self.settled(Lockdown.stop(self.guild, first, summary="First"))
				self.assert_locked(GENERAL, VOICE)
				self.assertFalse(self.allowed(OTHER, VOICE).speak)
				self.assertIn(Lockdown.INVITES_DISABLED, self.guild.features)
				await self.settled(Lockdown.stop(self.guild, last, summary="Last"))
				self.assert_as_before()
				self.assertEqual(self.guild.features, ["COMMUNITY"])

	async def test_a_category_that_opens_does_not_open_a_locked_channel(self) :
		twin = self.server.add(discord.VoiceChannel, 501, "twin", 2, parent=CATEGORY)
		self.server.set(CATEGORY, {})
		self.server.set(twin.id, {})
		await self.settled(Lockdown.start(self.guild, RAID, [twin], cause=Lockdown.STAFF, summary="Raid"))
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assertEqual(self.server.get(twin.id), self.server.get(CATEGORY), "or this test shows nothing")
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertFalse(twin.permissions_for(self.member(OTHER)).speak)
		await self.settled(Lockdown.stop(self.guild, RAID, summary="Over"))
		self.assertEqual(self.server.get(twin.id), {})

	async def test_a_category_locks_and_unlocks_what_is_in_it(self) :
		await self.settled(Lockdown.lock(self.guild, LOCK, [self.server.channel(CATEGORY)], ADMIN, summary="Lock"))
		self.assert_locked(CATEGORY, SYNCED)
		self.assertTrue(self.allowed(OTHER, GENERAL).send_messages)
		await self.settled(Lockdown.unlock(self.guild, LOCK, [self.server.channel(CATEGORY)], ADMIN, summary="Unlock"))
		self.assert_as_before()


class TestMaximum(SafetyCase) :

	async def due(self, hours) :
		Scheduler.run_due(datetime.now(timezone.utc) + timedelta(hours=hours))
		await self.settled(asyncio.sleep(0))

	async def test_it_ends_by_itself(self) :
		Panic.set_maximum(GUILD, 2)
		self.assertIsNone(Panic.ends_at(GUILD))
		self.assertIn("It ends by itself", await self.settled(Panic.on(self.guild, ADMIN)))
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assertEqual(len(Scheduler.pending(GUILD, Panic.END)), 1)
		await self.due(1.9)
		self.assert_locked(GENERAL)
		self.forget()
		await self.due(2.1)
		self.assert_as_before()
		self.assertIsNone(Panic.state(GUILD))
		self.assertIn("ended** by itself", self.log.call_args.args[2].text)

	async def test_ended_by_hand_first(self) :
		Panic.set_maximum(GUILD, 2)
		await self.settled(Panic.on(self.guild, ADMIN))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assertEqual(Scheduler.pending(GUILD), [])

	async def test_a_new_maximum_counts_for_now_too(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIsNone(Panic.ends_at(GUILD))
		Panic.set_maximum(GUILD, 3)
		self.assertEqual(Panic.ends_at(GUILD), Panic.state(GUILD).started_at + timedelta(hours=3))
		Panic.set_maximum(GUILD, 0)
		self.assertIsNone(Panic.ends_at(GUILD))

	async def test_during_an_outage_it_ends_later(self) :
		Panic.set_maximum(GUILD, 1)
		await self.settled(Panic.on(self.guild, ADMIN))
		self.guild.unavailable = True
		with self.assertLogs(level="WARNING") :
			await self.due(2)
		self.guild.unavailable = False
		await self.due(2)
		self.assert_as_before()


class TestOtherChanges(SafetyCase) :

	async def test_permissions_of_a_locked_channel_cannot_be_changed(self) :
		permissions = base.PermissionCommands(MagicMock())
		job = self.writer(GENERAL, VOICE).start()
		await self.finish(job)
		self.cog, safety = permissions, self.cog
		early = await self.run_command("undo")
		await self.settled(Lockdown.start(self.guild, RAID, [self.server.channel(GENERAL)], cause=Lockdown.STAFF,
		                                  summary="Raid"))
		interaction = await self.run_command("undo")
		self.assertIsNone(interaction.confirm)
		self.assertIn(f"The permissions of <#{GENERAL}> can't be changed now: raid protection is on", interaction.replies[0])
		pressed = await self.press(early.confirm, "Confirm")
		self.assertIn("can't be changed now", pressed.edits[0], "also when it was locked after the preview")
		self.assert_locked(GENERAL)
		self.assertIsNotNone((await self.run_command("copy", FORUM, VOICE, replace=True)).confirm)
		await self.settled(Lockdown.stop(self.guild, RAID, summary="Over"))
		self.assertIsNotNone((await self.run_command("undo")).confirm)
		self.cog = safety

	async def test_the_module_stays_on_while_channels_are_locked(self) :
		self.assertIsNone(why_not_off(self.member(ADMIN)))
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIn("/panic off", why_not_off(self.member(OWNER)))
		from modules import Modules as switch
		with patch.object(switch.Modules, "set_enabled") as saved, \
				patch.object(switch, "send_response", AsyncMock()) as answer :
			await switch.ModuleSwitch.switch.callback(None, self.interaction(OWNER), SimpleNamespace(value=Modules.SAFETY),
			                                          SimpleNamespace(value="off"))
		saved.assert_not_called()
		self.assertIn("Panic mode is on", answer.call_args.args[1])


class TestCommands(SafetyCase) :

	def command(self, name) :
		return next(c for c in self.cog.walk_app_commands() if c.qualified_name == name)

	async def test_who_may_use_it(self) :
		command = self.command("panic on")
		for user_id, allowed in ((OWNER, True), (ADMIN, True), (MOD, False), (OTHER, False)) :
			with self.subTest(user=user_id) :
				try :
					self.assertEqual(await command._check_can_run(self.interaction(user_id)), allowed)
				except discord.app_commands.CheckFailure :
					self.assertFalse(allowed)

	async def test_on_and_off(self) :
		interaction = await self.settled(self.run_command("panic on"))
		self.assertIn("Panic mode is on", interaction.replies[0])
		self.assertIn("🚨 on since", (await self.run_command("safety status")).replies[0])
		self.assertIn("5 of 5", (await self.settled(self.run_command("panic off"))).replies[0])
		self.assertIn("isn't on", (await self.run_command("panic off")).replies[0])
		self.assert_as_before()

	async def test_only_the_owner_changes_settings(self) :
		self.assertIn("Only the server owner", (await self.run_command("panic maximum", 4)).replies[0])
		self.assertIn("Only the server owner", (await self.run_command("safety alerts")).replies[0])
		self.assertIsNone(Panic.maximum(GUILD))

	async def test_the_owners_settings(self) :
		await self.command("panic maximum").callback(self.cog, owner := self.interaction(OWNER), 4)
		self.assertEqual((Panic.maximum(GUILD), "4 hours" in owner.replies[0]), (timedelta(hours=4), True))
		await self.command("safety alerts").callback(self.cog, self.interaction(OWNER), self.server.channel(GENERAL))
		self.assertEqual(Alerts.channel(self.guild).id, GENERAL)
		self.assertIn(f"<#{GENERAL}>", (await self.run_command("safety status")).replies[0])

	async def test_status_names_missing_permissions(self) :
		self.use(FULL & ~bits("manage_guild", "stream"))
		text = (await self.run_command("safety status")).replies[0]
		self.assertIn("**Manage Server**, to pause invites", text)
		self.assertIn("Stream", text)


class TestAlerts(SafetyCase) :

	def setUp(self) :
		super().setUp()
		patch.stopall()
		self.channel, self.owner = MagicMock(spec=discord.TextChannel), MagicMock()
		self.channel.send, self.owner.send = AsyncMock(), AsyncMock()

	async def alert(self, **options) :
		guild = SimpleNamespace(id=GUILD, name="Te*st", owner=self.owner, get_channel_or_thread=lambda i : self.channel)
		await Alerts._deliver(guild, "Help", None, options.get("owner", True))

	async def test_to_the_channel_and_the_owner(self) :
		await self.alert()
		self.assertEqual(self.channel.send.call_args.args[0], "Help")
		self.assertEqual(self.owner.send.call_args.args[0], "**Te\\*st**\nHelp")
		await self.alert(owner=False)
		self.assertEqual((self.channel.send.call_count, self.owner.send.call_count), (2, 1))

	async def test_closed_dms_do_not_stop_the_channel(self) :
		self.owner.send.side_effect = base.writer_tests.http_error(403, discord.Forbidden)
		with self.assertLogs(level="WARNING") :
			await self.alert()
		self.channel.send.assert_called_once()


if __name__ == "__main__" :
	unittest.main()
