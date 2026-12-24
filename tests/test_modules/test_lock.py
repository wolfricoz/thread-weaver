"""Tests for /lock and /unlock (classes/utility/ChannelLocks.py, modules/Lock.py, overhaul item 13-2).

Unlocking puts back exactly what was there; a timer opens the channel, also after a restart; a category does every
channel in it. The server is test_panic.py's: real discord.py objects, with every channel's permissions different.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.automod import Engine
from classes.kernel import Modules, Scheduler, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.permissions import Writer
from classes.permissions.Overrides import MEMBER, Override, Target, bits
from classes.safety import Lockdown, Panic
from classes.safety.Lockdown import LOCK, LockdownError
from classes.utility import ChannelLocks
from database.database import LockdownSnapshots, ScheduledActions
from modules.Lock import LockCommands
from tests.test_modules import test_permission_access as access
from tests.test_modules.test_panic import ALL, BEFORE, DOWN, MODS, SafetyCase
from tests.test_modules.test_permission_access import (ADMIN, CATEGORY, FORUM, GENERAL, GUILD, MOD, MOD_ROLE, OTHER,
                                                       SEND, SYNCED, VIEW, VOICE)


class LockCase(SafetyCase) :

	def setUp(self) :
		super().setUp()
		ConfigData().add_key(GUILD, Modules.get(Modules.UTILITY).key, "ENABLED")
		self.bot = SimpleNamespace(guilds=[self.guild], get_guild=lambda i : self.guild)
		self.locks = LockCommands(self.bot)
		self.addCleanup(Scheduler._handlers.pop, ChannelLocks.END, None)
		self.addCleanup(Scheduler._queued.clear)
		self.posts = []
		posts = self.posts

		async def send(channel, text, *, allowed_mentions) :
			assert allowed_mentions.to_dict() == discord.AllowedMentions.none().to_dict()
			posts.append((channel.id, text))

		patcher = patch.object(discord.TextChannel, "send", send)
		patcher.start()
		self.addCleanup(patcher.stop)

	async def ask(self, command, channel=GENERAL, user_id=ADMIN, **options) -> str :
		"""Runs /lock or /unlock with its checks, and returns the answer."""
		interaction = self.interaction(user_id)
		command = getattr(self.locks, command)
		self.assertTrue(await command._check_can_run(interaction))
		target = self.server.channel(channel) if channel else None
		await self.settled(command.callback(self.locks, interaction, target, **options))
		return interaction.replies[-1]

	def ends(self) -> dict[int, int] :
		"""Channel -> in how many minutes it opens."""
		now = datetime.now(timezone.utc)
		return {channel_id : round((when - now).total_seconds() / 60) for channel_id, when in
		        ChannelLocks.timers(GUILD).items()}

	async def wait(self, minutes) :
		"""Runs what is due after this many minutes, without moving the clock."""
		async def due() :
			Scheduler.run_due(datetime.now(timezone.utc) + timedelta(minutes=minutes, seconds=5))

		await self.settled(due())

	def restart(self) :
		self.forget()
		Scheduler._queued.clear()
		self.locks = LockCommands(self.bot)


class TestLock(LockCase) :

	async def test_lock_and_unlock_restore_exactly(self) :
		for channel_id in (GENERAL, VOICE, FORUM) :
			with self.subTest(channel=channel_id) :
				text = await self.ask("lock", channel_id)
				self.assertEqual(text, f"🔒 <#{channel_id}> is locked. Open it with `/unlock`.")
				self.assert_locked(channel_id)
				self.assertEqual(await self.ask("unlock", channel_id), f"🔓 <#{channel_id}> is open again.")
				self.assert_as_before()
				self.assertIn("isn't locked", await self.ask("unlock", channel_id))

	async def test_a_category_does_every_channel_in_it(self) :
		self.assertIn(f"<#{CATEGORY}> is locked", await self.ask("lock", CATEGORY, duration="1h"))
		self.assert_locked(CATEGORY, SYNCED)
		self.assertTrue(self.allowed(OTHER, GENERAL).send_messages)
		self.assertEqual(self.ends(), {CATEGORY : 60, SYNCED : 60})
		self.assertEqual(self.rows(ScheduledActions), 1)
		self.assertIn("is open again.", await self.ask("unlock", CATEGORY))
		self.assert_as_before()
		self.assertEqual(self.ends(), {})

	async def test_one_channel_of_a_locked_category(self) :
		await self.ask("lock", CATEGORY, duration="1h")
		await self.ask("unlock", SYNCED)
		self.assertTrue(self.allowed(OTHER, SYNCED).send_messages)
		self.assert_locked(CATEGORY)
		self.assertEqual(self.ends(), {CATEGORY : 60})
		await self.wait(60)
		self.assert_as_before()

	async def test_the_reason_is_logged_and_the_message_posted(self) :
		await self.ask("lock", reason="Spam *wave*\nx", message="Back soon @everyone")
		logged = "\n".join(call.args[2].text for call in self.log.call_args_list)
		self.assertIn(f"<@{ADMIN}> changed channel permissions. Locked #", logged)
		self.assertIn("(reason: Spam \\*wave\\* x): 1 of 1 channel changed.", logged)
		self.assertEqual(self.posts, [(GENERAL, "Back soon @everyone")])
		await self.ask("lock", message="again")
		self.assertEqual(len(self.posts), 1, "it was closed already")
		await self.ask("unlock", message="Open!")
		self.assertEqual(self.posts[1 :], [(GENERAL, "Open!")])

	async def test_messages_follow_automod(self) :
		with patch.object(Engine, "text_problem", AsyncMock(return_value="It has a word.")) :
			interaction = self.interaction()
			await self.locks.lock.callback(self.locks, interaction, None, message="bad")
		self.assertIn("I can't post that message: it has a word.", interaction.replies[0])
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_what_the_bot_cannot_do_is_said(self) :
		self.use(access.BASE)
		self.guild.me._permissions = None
		text = await self.ask("lock")
		self.assertIn("Members can still do this", text)
		self.use(SEND)
		text = await self.ask("lock")
		self.assertIn(f"❌ I couldn't lock <#{GENERAL}>: Forum Manager is missing", text)
		self.assertNotIn("is locked", text)

	async def test_nothing_is_locked_that_cannot_be_saved(self) :
		with patch.object(Lockdown.LockdownTransactions, "hold", side_effect=DOWN), self.assertLogs(level="ERROR") :
			self.assertIn("❌ I couldn't save", await self.ask("lock", duration="1h"))
		self.assert_as_before()
		self.assertEqual(self.ends(), {})


class TestWho(LockCase) :

	async def test_the_channel_that_is_locked_counts(self) :
		StaffScopes.StaffScopeTransactions().set_role(GUILD, MOD_ROLE, StaffScopes.MODERATOR, StaffScopes.LOCK_CHANNELS,
		                                              f"{GENERAL},{SYNCED}")
		StaffScopes.clear_cache()
		self.assertIn("is locked", await self.ask("lock", user_id=MOD))
		for command in ("lock", "unlock") :
			self.assertIn(f"You can't lock or unlock <#{FORUM}>", await self.ask(command, FORUM, user_id=MOD))
			text = await self.ask(command, CATEGORY, user_id=MOD)
			self.assertIn(f"You can't lock or unlock <#{CATEGORY}>.", text, "one channel in it isn't enough")

	async def test_a_thread_is_not_a_channel(self) :
		interaction = self.interaction()
		interaction.channel = MagicMock(spec=discord.Thread)
		await self.locks.lock.callback(self.locks, interaction, None)
		self.assertIn("/post lock", interaction.replies[0])

	async def test_strange_durations(self) :
		for text in ("10", "soon", "10s", "3000d", "0m") :
			self.assertIn("I don't understand", await self.ask("lock", duration=text))
		self.assertEqual(self.rows(LockdownSnapshots), 0)


class TestTimer(LockCase) :

	async def test_it_opens_by_itself_also_after_a_restart(self) :
		text = await self.ask("lock", duration="2h")
		self.assertRegex(text, r"is locked until <t:\d+:f> \(<t:\d+:R>\)\.")
		await self.wait(119)
		self.assert_locked(GENERAL)
		self.restart()
		await self.wait(120)
		self.assert_as_before()
		self.assertEqual(self.rows(ScheduledActions), 0)

	async def test_unlocking_by_hand_cancels_it(self) :
		await self.ask("lock", duration="2h")
		await self.ask("unlock")
		self.assertEqual(self.rows(ScheduledActions), 0)
		await self.ask("lock")
		await self.wait(120)
		self.assert_locked(GENERAL)

	async def test_locking_again_changes_the_end(self) :
		await self.ask("lock", duration="2h")
		await self.ask("lock", duration="1h")
		self.assertEqual(self.ends(), {GENERAL : 60})
		await self.ask("lock")
		self.assertEqual(self.ends(), {})
		await self.wait(120)
		self.assert_locked(GENERAL)

	async def test_a_category_keeps_the_later_end_of_its_channels(self) :
		await self.ask("lock", SYNCED)
		await self.ask("lock", CATEGORY, duration="1h")
		self.assertEqual(self.ends(), {CATEGORY : 60})
		await self.wait(60)
		self.assert_locked(SYNCED)
		self.assertTrue(self.allowed(OTHER, CATEGORY).send_messages)
		await self.ask("unlock", SYNCED)
		self.assert_as_before()
		await self.ask("lock", SYNCED, duration="10m")
		await self.ask("lock", CATEGORY, duration="1h")
		self.assertEqual(self.ends(), {CATEGORY : 60, SYNCED : 60})
		await self.ask("lock", CATEGORY, duration="30m")
		self.assertEqual(self.ends(), {CATEGORY : 30, SYNCED : 60})

	async def test_a_channel_that_looks_like_its_category_stays_locked(self) :
		twin = self.server.add(discord.VoiceChannel, 501, "twin", 2, parent=CATEGORY)
		self.server.set(CATEGORY, {})
		self.server.set(twin.id, {})
		await self.ask("lock", twin.id)
		await self.ask("lock", CATEGORY, duration="1h")
		self.assertEqual(self.server.get(twin.id), self.server.get(CATEGORY), "or this test shows nothing")
		await self.wait(60)
		self.assertFalse(twin.permissions_for(self.member(OTHER)).speak)
		self.assertEqual(self.server.get(CATEGORY), {})

	async def test_a_restart_halfway(self) :
		"""The end is booked before the first channel is locked, and what was halfway is finished."""
		with patch.object(Lockdown, "_write", side_effect=KeyboardInterrupt), self.assertRaises(BaseException) :
			await ChannelLocks.lock(self.guild, self.server.channel(CATEGORY), ADMIN,
			                        until=datetime.now(timezone.utc) + timedelta(hours=1))
		self.restart()
		self.assertEqual(self.ends(), {CATEGORY : 60, SYNCED : 60})
		await self.settled(Lockdown.resume(self.guild))
		self.assert_locked(CATEGORY, SYNCED)
		await self.wait(60)
		self.assert_as_before()

	async def test_tried_again_when_it_does_not_work(self) :
		await self.ask("lock", duration="1h")
		self.guild.unavailable = True
		await self.wait(60)
		self.assertEqual(self.ends(), {GENERAL : 5})
		self.guild.unavailable = False
		with patch.object(Lockdown, "unlock", side_effect=LockdownError("no")), self.assertLogs(level="ERROR") :
			await self.wait(5)
		self.assertEqual(self.ends(), {GENERAL : 5})
		failed = SimpleNamespace(failed=[(self.server.channel(GENERAL), "no permission")])
		with patch.object(Lockdown, "unlock", AsyncMock(return_value=failed)), \
				patch.object(ChannelLocks.LogRouter, "post") as post :
			for _ in range(ChannelLocks.MAX_TRIES) :
				await self.wait(5)
		self.assertEqual(self.ends(), {})
		self.assertIn("(no permission)", post.call_args.args[2].text)
		post.assert_called_once()

	async def test_locked_again_in_the_last_moment(self) :
		await self.ask("lock", duration="1h")
		old = Scheduler.pending(GUILD, ChannelLocks.END)[0]
		await self.ask("lock", duration="3h")
		await self.settled(ChannelLocks._open(self.guild, old))
		self.assert_locked(GENERAL)

	async def test_a_deleted_channel(self) :
		await self.ask("lock", duration="1h")
		self.guild._remove_channel(self.server.channel(GENERAL))
		self.assertIsNone(ChannelLocks.why_not_off(self.guild))
		await self.wait(60)
		self.assertEqual((self.rows(ScheduledActions), self.rows(LockdownSnapshots)), (0, 0))


class TestNewChannels(LockCase) :
	"""Discord copies a category's overrides to a channel made in it. During a lock that's the locked state."""

	EXTRA = {MODS : Override(allow=bits("manage_messages"))}

	def create(self, overrides=None, **ids) -> int :
		"""Makes a channel in the category as Discord's client does, with a role added, and returns its id."""
		channel_id = ids.get("channel_id") or discord.utils.time_snowflake(datetime.now(timezone.utc)) + len(self.guild.channels)
		self.server.add(discord.TextChannel, channel_id, "new", 0, parent=CATEGORY)
		copied = self.server.get(CATEGORY) | self.EXTRA
		self.server.set(channel_id, copied if overrides is None else overrides)
		return channel_id

	def assert_open(self, channel_id) :
		self.assertEqual(self.server.get(channel_id), BEFORE[CATEGORY] | self.EXTRA)

	async def test_it_opens_with_its_category(self) :
		await self.ask("lock", CATEGORY)
		new = self.create()
		self.assert_locked(new)
		await self.ask("unlock", CATEGORY)
		self.assert_open(new)
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_by_the_timer(self) :
		await self.ask("lock", CATEGORY, duration="1h")
		new = self.create()
		await self.wait(60)
		self.assert_open(new)
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_panic_mode_and_raid_protection(self) :
		for reason in (Lockdown.PANIC, Lockdown.RAID) :
			with self.subTest(reason) :
				begin = Lockdown.start(self.guild, reason, self.guild.channels, cause=Lockdown.STAFF, summary="On")
				await self.settled(begin)
				new = self.create()
				await self.settled(Lockdown.stop(self.guild, reason, summary="Off"))
				self.assert_open(new)
				self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_panic_mode_twice(self) :
		"""The second time saves the new channel, but not in its locked state."""
		await self.settled(Panic.on(self.guild, ADMIN))
		new = self.create()
		await self.settled(Panic.on(self.guild, ADMIN))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_open(new)

	async def test_two_reasons_in_any_order(self) :
		for first in ("panic", "lock") :
			with self.subTest(first) :
				await self.ask("lock", CATEGORY, duration="1h")
				new = self.create()
				await self.settled(Panic.on(self.guild, ADMIN))
				ends = [Panic.off(self.guild, ADMIN), ChannelLocks.unlock(self.guild, self.server.channel(CATEGORY), ADMIN)]
				if first == "lock" :
					ends.reverse()
				await self.settled(ends[0])
				self.assert_locked(new, CATEGORY)
				await self.settled(ends[1])
				self.assert_open(new)
				self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_opened_by_itself(self) :
		await self.ask("lock", CATEGORY, duration="1h")
		new = self.create()
		self.assertEqual(await self.ask("unlock", new), f"🔓 <#{new}> is open again.")
		self.assert_open(new)
		self.assert_locked(CATEGORY, SYNCED)

	async def test_made_while_the_category_opens(self) :
		await self.ask("lock", CATEGORY)
		made, edit = [], self.server.edit

		async def slow(channel_id, **data) :
			if not made :
				made.append(self.create())
			return await edit(channel_id, **data)

		self.server.state.http.edit_channel.side_effect = slow
		await self.ask("unlock", CATEGORY)
		self.assert_open(made[0])

	async def test_tried_again_when_it_fails(self) :
		await self.ask("lock", CATEGORY)
		new = self.create()
		self.server.errors = {new : access.writer_tests.http_error(500)}
		self.assertIn(f"<#{new}>", await self.ask("unlock", CATEGORY))
		self.assert_locked(new)
		self.server.errors = {}
		await self.ask("unlock", CATEGORY)
		self.assert_open(new)

	async def test_a_new_channel_that_staff_made_private_stays_private(self) :
		bot = Target(MEMBER, self.guild.me.id)
		await self.ask("lock", CATEGORY)
		new, hidden = self.create(), self.create()  # the second one is hidden from the bot too
		locked = self.server.get(new)
		private = locked | {ALL : locked[ALL].merge(deny=VIEW)}
		self.server.set(new, private | {bot : locked[bot].merge(allow=VIEW)})
		self.server.set(hidden, private)
		self.assertIn("is open again", await self.ask("unlock", CATEGORY))
		self.assertFalse(self.allowed(OTHER, new).view_channel or self.allowed(OTHER, hidden).view_channel)
		self.assertEqual((self.server.get(new)[ALL], self.server.get(hidden)), (Override(deny=VIEW), private))
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_permissions_that_staff_set_are_left_alone(self) :
		own = {ALL : Override(deny=SEND)}, {ALL : Override(deny=VIEW), MODS : Override(allow=VIEW)}, {}
		await self.ask("lock", CATEGORY)
		made = [self.create(overrides) for overrides in own]
		await self.ask("unlock", CATEGORY)
		self.assertEqual([self.server.get(channel_id) for channel_id in made], list(own))
		self.assertEqual(self.rows(LockdownSnapshots), 0)

	async def test_an_older_channel_is_left_alone(self) :
		"""One that was read-only before the lock, and opened by itself, isn't new."""
		await self.ask("lock", CATEGORY)
		old = self.create(channel_id=502)
		looks = self.server.get(old)
		await self.ask("unlock", CATEGORY)
		self.assertEqual(self.server.get(old), looks)

	async def test_its_permissions_cannot_be_changed_meanwhile(self) :
		await self.ask("lock", CATEGORY)
		new, own = self.create(), self.create({})
		self.assertIn("/unlock", Lockdown.refusal(GUILD, [self.server.channel(new)]))
		self.assertIsNone(Lockdown.refusal(GUILD, [self.server.channel(own)]))


class TestTogether(LockCase) :

	async def test_panic_mode_keeps_it_closed(self) :
		await self.ask("lock")
		await self.settled(Panic.on(self.guild, ADMIN))
		text = await self.ask("unlock", message="Open!")
		self.assertIn(f"⚠️ <#{GENERAL}> stays closed for now: panic mode is on (`/panic off` ends it).", text)
		self.assertNotIn("open again", text)
		self.assertEqual(self.posts, [])
		self.assert_locked(GENERAL)
		self.assertIn("isn't locked", await self.ask("unlock"))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_as_before()

	async def test_locked_while_panic_mode_is_on(self) :
		await self.settled(Panic.on(self.guild, ADMIN))
		self.assertIn("was closed already: panic mode", await self.ask("lock"))
		await self.settled(Panic.off(self.guild, ADMIN))
		self.assert_locked(GENERAL)
		await self.ask("unlock")
		self.assert_as_before()

	async def test_other_permission_changes_are_refused(self) :
		"""/permissions undo and copy would open the channel, and be lost when it's unlocked."""
		job = self.writer(GENERAL, VOICE).start()
		await self.finish(job)
		await self.ask("lock")
		self.cog = access.PermissionCommands(MagicMock())
		undo = await self.run_command("undo")
		self.assertIsNone(undo.confirm)
		self.assertIn(f"The permissions of <#{GENERAL}> can't be changed now: it's locked (`/unlock` opens it)", undo.replies[0])
		self.assertIn("can't be changed now", (await self.run_command("copy", FORUM, GENERAL, replace=True)).replies[0])
		self.assert_locked(GENERAL)
		await self.ask("unlock")
		self.assertIsNotNone((await self.run_command("undo")).confirm)

	async def test_it_never_waits_in_the_queue(self) :
		"""The writer works through the queue, so a queued task that waits for it would wait for itself."""
		await self.ask("lock", duration="1h")
		action, = Scheduler.pending(GUILD, ChannelLocks.END)
		with patch.object(ChannelLocks, "spawn") as spawn :
			await Scheduler._handlers[ChannelLocks.END](action)
		spawn.call_args.args[0].close()
		self.assertEqual(Writer._running, set())
		self.assertTrue(Queue().empty())

	async def test_the_module_stays_on_while_something_is_locked(self) :
		from modules import Modules as switch
		await self.ask("lock")
		with patch.object(switch.Modules, "set_enabled") as saved, \
				patch.object(switch, "send_response", AsyncMock()) as answer :
			await switch.ModuleSwitch.switch.callback(None, self.interaction(), SimpleNamespace(value=Modules.UTILITY),
			                                          SimpleNamespace(value="off"))
		saved.assert_not_called()
		self.assertIn(f"<#{GENERAL}>. Open them with `/unlock` first", answer.call_args.args[1])
		self.assertEqual(Lockdown.reasons(GUILD), {GENERAL : {LOCK}})


if __name__ == "__main__" :
	unittest.main()
