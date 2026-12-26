"""Tests for channel snapshots and restoring deleted channels (classes/safety/ServerSnapshots.py and ChannelRestore.py,
/snapshot, the button under an anti-nuke alert; runbook item 11-5).

The server is real discord.py objects; `Snapshots.Case.create` is Discord's side of making a channel. A restart is played
by forgetting what is in memory.
"""
import asyncio
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from discord import AuditLogAction
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from classes.kernel import Modules, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.logging import AuditLogs, entries
from classes.permissions import Overrides
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits
from classes.safety import AntiNuke, ChannelRestore, Lockdown, Panic, ServerSnapshots, Snapshots
from classes.safety.ChannelRestore import RestoreError
from classes.safety.Lockdown import LOCK
from classes.support import RetentionPolicy
from database.database import ChannelSnapshots, RestoredChannels
from database.exceptions.CommitError import CommitError
from database.transactions.RestoredChannelTransactions import RestoredChannelTransactions
from database.transactions.SnapshotTransactions import SnapshotTransactions
from listeners import AuditLogListener as listener
from tasks import SnapshotTask
from tests.test_modules import test_antinuke as base
from tests.test_modules.test_panic import BEFORE
from tests.test_modules.test_permission_access import (ADMIN, BOT_ROLE, CATEGORY, FORUM, GENERAL, GUILD, MEMBERS, MOD,
                                                       MOD_ROLE, OTHER, OWNER, SYNCED, VOICE)
from tests.test_modules.test_permission_writer import BOT, http_error
from views.moderation.QuarantineAlert import alert_view
from views.moderation.RestoreChannels import ConfirmRestore, RestoreChannelsButton

DOWN = OperationalError("SELECT", {}, Exception("down"))
MISSING_ROLE, GONE_MEMBER = 4040, 4041


class SnapshotCase(base.AntiNukeCase) :

	def setUp(self) :
		super().setUp()
		ServerSnapshots.reset()
		AuditLogs.reset()
		self.addCleanup(ServerSnapshots.reset)
		for target, name, value in ((ChannelRestore, "SETTLE", 1), (ChannelRestore.LogRouter, "post", self.log)) :
			patcher = patch.object(target, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def use(self, bot_permissions) :
		super().use(bot_permissions)
		self.created = []  # what was sent to Discord
		self.refuse = {}  # name -> what Discord answers, once per item
		self.tells = True  # whether Discord tells the bot about new channels
		self.next_id = discord.utils.time_snowflake(discord.utils.utcnow())
		self.server.state.http.create_channel = AsyncMock(side_effect=self.create)

	async def create(self, guild_id, kind, *, reason=None, **options) :
		await asyncio.sleep(0)
		self.created.append(options | {"type" : kind, "reason" : reason})
		if answers := self.refuse.get(options["name"]) :
			raise answers.pop(0)
		self.next_id += 1
		tags = [{"id" : str(i), **tag} for i, tag in enumerate(options.pop("available_tags", []), start=900)]
		data = {"id" : str(self.next_id), "type" : kind, "available_tags" : tags, **options}
		if self.tells :
			self.arrive(data)
		return data

	def arrive(self, data) :
		"""Discord tells the bot about a new channel."""
		kind, _ = discord.channel._guild_channel_factory(data["type"])
		if data["type"] in (2, 13) :
			data = {"bitrate" : 64000, "user_limit" : 0} | data
		self.guild._add_channel(kind(state=self.server.state, guild=self.guild, data=data))

	async def delete(self, *channel_ids) :
		"""Someone deletes these channels. Discord takes a deleted category's channels out of it."""
		events = listener.AuditLogListener(None)
		for channel_id in channel_ids :
			channel = self.guild.get_channel(channel_id)
			inside = list(channel.channels) if isinstance(channel, discord.CategoryChannel) else []
			self.guild._remove_channel(channel)
			await events.note_for_snapshots(channel)
			for child in inside :
				before = SimpleNamespace(category_id=channel_id)
				child.category_id = None
				await events.note_lost_category(before, child)

	def take(self, reason=Snapshots.DAILY) :
		return ServerSnapshots.read(self.guild, ServerSnapshots.take(self.guild, reason))

	async def restore(self, snapshot, by=OWNER) :
		return await self.settled(ChannelRestore.restore(self.guild, snapshot, by))

	def named(self, name) -> list[discord.abc.GuildChannel] :
		return [channel for channel in self.guild.channels if channel.name == name]

	def one(self, name) -> discord.abc.GuildChannel :
		found = self.named(name)
		self.assertEqual(len(found), 1, name)
		return found[0]


class TestTaking(SnapshotCase) :

	def test_it_has_what_is_needed_to_make_the_channel_again(self) :
		self.server.add(discord.TextChannel, 201, "rules", 0, parent=CATEGORY, position=4, topic="Read this", nsfw=True,
		                rate_limit_per_user=30, default_auto_archive_duration=4320)
		saved = self.take().channels[201]
		self.assertEqual((saved["name"], saved["type"], saved["category"], saved["position"]), ("rules", 0, CATEGORY, 4))
		self.assertEqual(saved["settings"], {"topic" : "Read this", "nsfw" : True, "rate_limit_per_user" : 30,
		                                     "default_auto_archive_duration" : 4320})

	def test_a_permission_change_saves_no_more_than_before(self) :
		row_id = Snapshots.take(self.guild, [self.server.channel(GENERAL)], Snapshots.PERMISSION_CHANGE)
		self.assertNotIn("settings", Snapshots.read(GUILD, row_id).channels[GENERAL])
		self.assertIsNone(ServerSnapshots.read(self.guild, row_id), "it can't be restored from")
		self.assertEqual(ServerSnapshots.for_server(self.guild), [])

	async def test_a_locked_channel_is_saved_as_it_is_when_open(self) :
		await self.settled(Lockdown.lock(self.guild, LOCK, [self.server.channel(GENERAL)], OWNER, summary="Lock"))
		self.assertNotEqual(self.server.get(GENERAL), BEFORE[GENERAL])
		self.assertEqual(self.take().overrides(GENERAL), BEFORE[GENERAL])

	async def test_so_is_everything_in_panic_mode(self) :
		await self.settled(Panic.on(self.guild, OWNER))
		snapshot = self.take()
		for channel_id, overrides in BEFORE.items() :
			with self.subTest(channel=channel_id) :
				self.assertEqual(snapshot.overrides(channel_id), overrides)

	async def test_and_one_that_was_made_in_a_locked_category_and_deleted_again(self) :
		category = self.server.channel(CATEGORY)
		await self.settled(Lockdown.lock(self.guild, LOCK, [category], OWNER, summary="Lock"))
		new = self.server.add(discord.TextChannel, discord.utils.time_snowflake(discord.utils.utcnow() + timedelta(seconds=5)),
		                      "new", 0, parent=CATEGORY, permission_overwrites=Overrides.payload(Overrides.read(category)))
		await self.delete(new.id)
		self.assertEqual(self.take(Snapshots.ANTI_NUKE).overrides(new.id), BEFORE[CATEGORY])

	async def test_anti_nuke_also_saves_what_was_just_deleted(self) :
		await self.delete(CATEGORY, SYNCED)
		self.assertNotIn(SYNCED, self.take().channels, "staff can delete a channel too, so not in the daily one")
		saved = self.take(Snapshots.ANTI_NUKE).channels
		self.assertEqual(saved[SYNCED]["category"], CATEGORY, "Discord took it out of its category first")
		self.assertIn(CATEGORY, saved)

	async def test_a_deleted_channel_is_forgotten_after_ten_minutes(self) :
		await self.delete(GENERAL)
		with patch.object(ServerSnapshots.time, "monotonic", return_value=time.monotonic() + ServerSnapshots.REMEMBER + 1) :
			self.assertNotIn(GENERAL, self.take(Snapshots.ANTI_NUKE).channels)
			await self.delete(VOICE)
		self.assertEqual(list(ServerSnapshots._gone[GUILD]), [VOICE])

	async def test_nothing_is_remembered_with_the_module_off(self) :
		ConfigData().add_key(GUILD, Modules.get(Modules.SAFETY).key, "DISABLED", overwrite=True)
		await self.delete(CATEGORY, GENERAL)
		self.assertEqual((ServerSnapshots._gone, ServerSnapshots._moved), ({}, {}))

	async def test_before_acting(self) :
		first = ServerSnapshots.before_acting(self.guild, Snapshots.ANTI_NUKE)
		self.assertEqual(ServerSnapshots.before_acting(self.guild, Snapshots.ANTI_NUKE), first, "nothing changed since")
		self.assertNotEqual(ServerSnapshots.before_acting(self.guild, Snapshots.STAFF_MODE), first)
		await self.delete(GENERAL)
		self.assertNotEqual(ServerSnapshots.before_acting(self.guild, Snapshots.ANTI_NUKE), first)

	def test_before_acting_never_raises(self) :
		for error in (CommitError(), DOWN, RuntimeError("x")) :
			with self.subTest(error=error), patch.object(ServerSnapshots, "take", side_effect=error), \
					self.assertLogs(level="ERROR") :
				self.assertIsNone(ServerSnapshots.before_acting(self.guild, Snapshots.STAFF_MODE))
		self.guild.unavailable = True
		self.assertIsNone(ServerSnapshots.before_acting(self.guild, Snapshots.STAFF_MODE))

	def test_a_big_server_is_quick(self) :
		for i in range(495) :
			self.server.add(discord.TextChannel, 5000 + i, f"room-{i}", 0)
			self.server.set(5000 + i, {Target(MEMBER, 9000 + n) : Override(allow=1) for n in range(10)})
		start = time.perf_counter()
		ServerSnapshots.take(self.guild, Snapshots.ANTI_NUKE)
		self.assertLess(time.perf_counter() - start, 1)


class TestDaily(SnapshotCase) :

	def setUp(self) :
		super().setUp()
		self.now = datetime(2026, 5, 5, 12, tzinfo=timezone.utc)
		self.guild.id = self.guild_id = GUILD

	def last(self, when) :
		with SnapshotTransactions().createsession() as session, session.begin() :
			session.execute(update(ChannelSnapshots).values(taken_at=when))

	def test_once_a_day_at_the_servers_own_time(self) :
		"""This server's ID gives 00:00."""
		self.assertEqual(ServerSnapshots.due([self.guild], self.now), [self.guild], "it never had one")
		ServerSnapshots.take(self.guild, Snapshots.DAILY)
		self.last(datetime(2026, 5, 5, 0, 5, tzinfo=timezone.utc))
		self.assertEqual(ServerSnapshots.due([self.guild], self.now), [])
		self.assertEqual(ServerSnapshots.due([self.guild], self.now + timedelta(days=1)), [self.guild])

	def test_servers_are_spread_over_the_day(self) :
		other = SimpleNamespace(id=(18 * 60) << 22, unavailable=False, channels=[1])
		with patch.object(Modules, "is_enabled", return_value=True), \
				patch.object(SnapshotTransactions, "last_taken", return_value={other.id : self.now - timedelta(hours=17)}) :
			self.assertEqual(ServerSnapshots.due([other], self.now), [], "its turn is at 18:00")
			self.assertEqual(ServerSnapshots.due([other], self.now + timedelta(hours=7)), [other])

	def test_an_anti_nuke_snapshot_does_not_count(self) :
		ServerSnapshots.take(self.guild, Snapshots.ANTI_NUKE)
		self.assertEqual(ServerSnapshots.due([self.guild], self.now), [self.guild])

	def test_not_for_everyone(self) :
		self.guild.unavailable = True
		self.assertEqual(ServerSnapshots.due([self.guild], self.now), [])
		self.guild.unavailable = False
		ConfigData().add_key(GUILD, Modules.get(Modules.SAFETY).key, "DISABLED", overwrite=True)
		self.assertEqual(ServerSnapshots.due([self.guild], self.now), [])

	async def test_one_failure_does_not_stop_the_task(self) :
		second = SimpleNamespace(id=2, unavailable=False)
		task = SimpleNamespace(bot=SimpleNamespace(guilds=[]), _take=SnapshotTask.SnapshotTask._take)
		with patch.object(ServerSnapshots, "due", return_value=[self.guild, second]), \
				patch.object(ServerSnapshots, "take", side_effect=[CommitError(), 5]) as take, \
				patch.object(SnapshotTask, "PAUSE", 0), self.assertLogs(level="ERROR") :
			await SnapshotTask.SnapshotTask.take_daily.coro(task)
		self.assertEqual([call.args[0] for call in take.call_args_list], [self.guild, second])

	def test_they_are_gone_after_seven_days(self) :
		RestoredChannelTransactions().claim(GUILD, GENERAL)
		ServerSnapshots.take(self.guild, Snapshots.DAILY)
		purges = {purge.name : purge for purge in RetentionPolicy.registered()}
		now = datetime.now(timezone.utc)
		for age, left in ((timedelta(days=6), 1), (timedelta(days=8), 0)) :
			self.last(now - age)
			with SnapshotTransactions().createsession() as session, session.begin() :
				session.execute(update(RestoredChannels).values(started_at=now - age))
			for name in ("channel snapshots", "restored channels") :
				self.assertEqual(purges[name].days, 7)
				purges[name].run(purges[name].days)
			self.assertEqual((self.rows(ChannelSnapshots), self.rows(RestoredChannels)), (left, left))


class TestRestore(SnapshotCase) :

	async def test_a_deleted_channel_comes_back_as_it_was(self) :
		self.server.channel(GENERAL)._update(self.guild, {"name" : "general", "position" : 7, "type" : 0, "topic" : "Hi",
		                                                  "nsfw" : True, "parent_id" : CATEGORY,
		                                                  "permission_overwrites" : Overrides.payload(BEFORE[GENERAL])})
		snapshot = self.take()
		await self.delete(GENERAL)
		result = await self.restore(snapshot)
		channel = self.one("general")
		self.assertEqual(result.made, [channel.id])
		self.assertEqual((channel.position, channel.topic, channel.nsfw, channel.category_id), (7, "Hi", True, CATEGORY))
		self.assertEqual(Overrides.read(channel), BEFORE[GENERAL], "also a permission that discord.py doesn't know")
		self.assertIn(f"<#{channel.id}>", result.text)

	async def test_a_forum_has_its_tags(self) :
		snapshot = self.take()
		await self.delete(FORUM)
		await self.restore(snapshot)
		tag = self.one("help").available_tags[0]
		self.assertEqual((tag.name, tag.moderated, str(tag.emoji)), ("Solved", True, "✅"))

	async def test_existing_channels_are_never_touched(self) :
		snapshot = self.take()
		self.server.set(VOICE, {})
		await self.delete(GENERAL)
		await self.restore(snapshot)
		self.assertEqual(self.server.get(VOICE), {})
		self.assertEqual([options["name"] for options in self.created], ["general"])
		self.assertEqual(self.server.order, [], "nothing was edited")

	async def test_the_category_comes_first_and_its_channels_go_in_it(self) :
		snapshot = self.take()
		await self.delete(CATEGORY, SYNCED)
		result = await self.restore(snapshot)
		self.assertEqual([options["name"] for options in self.created], ["Area", "synced"])
		self.assertEqual(self.one("synced").category_id, self.one("Area").id)
		self.assertEqual(result.failed, [])

	async def test_a_channel_that_is_restored_later_finds_its_new_category(self) :
		snapshot = self.take()
		await self.delete(CATEGORY)
		await self.restore(snapshot)
		await self.delete(SYNCED)
		await self.restore(snapshot)
		self.assertEqual(self.one("synced").category_id, self.one("Area").id)

	async def test_twice_makes_nothing_twice(self) :
		snapshot = self.take()
		await self.delete(GENERAL, VOICE)
		await self.restore(snapshot)
		again = await self.restore(snapshot)
		self.assertEqual((len(self.created), again.made, again.failed), (2, [], []))

	async def test_not_even_before_discord_told_about_them(self) :
		snapshot = self.take()
		await self.delete(GENERAL)
		self.tells = False
		await self.restore(snapshot)
		await self.restore(snapshot)
		self.assertEqual(len(self.created), 1)

	async def test_deleted_again_right_away(self) :
		snapshot = self.take()
		await self.delete(GENERAL)
		await self.delete((await self.restore(snapshot)).made[0])
		self.assertEqual(len((await self.restore(snapshot)).made), 1)

	async def test_a_forum_that_asks_for_a_tag(self) :
		self.server.channel(FORUM)._flags = ChannelRestore.REQUIRE_TAG
		snapshot = self.take()
		await self.delete(FORUM)
		self.server.state.http.edit_channel = AsyncMock()
		result = await self.restore(snapshot)
		edit = self.server.state.http.edit_channel.call_args
		self.assertEqual((edit.args, edit.kwargs["flags"]), ((result.made[0],), ChannelRestore.REQUIRE_TAG))
		self.server.state.http.edit_channel.side_effect = http_error(500)
		await self.delete(result.made[0])
		self.assertIn("no longer asks for a tag", (await self.restore(snapshot)).text)

	async def test_two_at_once(self) :
		snapshot = self.take()
		await self.delete(GENERAL, VOICE)
		results = await self.settled(asyncio.gather(
			*(ChannelRestore.restore(self.guild, snapshot, OWNER) for _ in range(2)), return_exceptions=True))
		self.assertEqual(sorted(type(result).__name__ for result in results), ["RestoreError", "Restored"])
		self.assertEqual(len(self.created), 2)

	async def test_a_restart_right_after_discord_made_one(self) :
		"""It was made, but the bot stopped before it knew the ID."""
		snapshot = self.take()
		await self.delete(GENERAL, VOICE)
		with patch.object(RestoredChannelTransactions, "finish", side_effect=DOWN), self.assertLogs(level="ERROR"), \
				self.assertRaises(RestoreError) :
			await self.restore(snapshot)
		self.assertEqual(len(self.created), 1)
		ServerSnapshots.reset()
		result = await self.restore(snapshot)
		self.assertEqual((len(self.created), len(result.made)), (2, 1), result)
		self.one("general")
		self.one("Voice")

	async def test_after_no_answer_the_next_try_looks_first(self) :
		snapshot = self.take()
		await self.delete(GENERAL)
		self.refuse["general"] = [TimeoutError()]
		result = await self.restore(snapshot)
		self.assertIn("took too long", result.failed[0][1])
		self.arrive({"id" : str(self.next_id + 50), "type" : 0, "name" : "general", "position" : 0, "permission_overwrites" : []})
		self.assertEqual((await self.restore(snapshot)).made, [])
		self.one("general")

	async def test_an_older_channel_with_the_same_name_is_not_mistaken_for_it(self) :
		self.server.add(discord.TextChannel, 201, "general", 0)
		snapshot = self.take()
		await self.delete(GENERAL)
		RestoredChannelTransactions().claim(GUILD, GENERAL)
		await self.restore(snapshot)
		self.assertEqual(len(self.named("general")), 2)

	async def test_deleted_again_and_restored_from_either_snapshot(self) :
		old = self.take()
		await self.delete(GENERAL)
		first = (await self.restore(old)).made[0]
		ServerSnapshots.reset()
		new = self.take()
		await self.delete(first)
		await self.restore(new)
		self.assertEqual(ServerSnapshots.deleted(self.guild, old), [], "what it was restored as was restored too")
		self.one("general")

	async def test_roles_and_members_that_are_gone(self) :
		self.server.set(GENERAL, {Target(ROLE, GUILD) : Override(deny=bits("view_channel")),
		                          Target(ROLE, MISSING_ROLE) : Override(allow=bits("view_channel")),
		                          Target(MEMBER, GONE_MEMBER) : Override(deny=bits("view_channel"))})
		snapshot = self.take()
		await self.delete(GENERAL)
		await self.restore(snapshot)
		self.assertEqual(set(Overrides.read(self.one("general"))), {Target(ROLE, GUILD), Target(MEMBER, GONE_MEMBER)},
		                 "a member who left keeps their deny for when they return")

	async def test_what_the_bot_may_not_do_itself(self) :
		"""An allow is left out. Without a deny the channel would be more open than it was, so it stays away."""
		self.server.set(GENERAL, {Target(ROLE, MOD_ROLE) : Override(allow=bits("send_messages", "ban_members"))})
		self.server.set(VOICE, {Target(ROLE, GUILD) : Override(deny=bits("priority_speaker"))})
		self.guild.get_role(BOT_ROLE)._permissions &= ~bits("priority_speaker", "ban_members")
		snapshot = self.take()
		await self.delete(GENERAL, VOICE)
		result = await self.restore(snapshot)
		self.assertEqual(Overrides.read(self.one("general")), {Target(ROLE, MOD_ROLE) : Override(allow=bits("send_messages"))})
		self.assertEqual(self.named("Voice"), [])
		self.assertIn("Priority Speaker", result.text)

	async def test_without_the_permissions_nothing_happens(self) :
		snapshot = self.take()
		await self.delete(GENERAL)
		self.guild.get_role(BOT_ROLE)._permissions &= ~bits("manage_channels")
		with self.assertRaisesRegex(RestoreError, "Manage Channels") :
			await self.restore(snapshot)
		self.guild.unavailable = True
		with self.assertRaisesRegex(RestoreError, "isn't giving me") :
			await self.restore(snapshot)
		self.assertEqual(self.created, [])

	async def test_one_that_discord_refuses_does_not_stop_the_rest(self) :
		snapshot = self.take()
		await self.delete(GENERAL, VOICE)
		self.refuse["general"] = [http_error(403, discord.Forbidden)]
		with self.assertLogs(level="WARNING") :
			result = await self.restore(snapshot)
		self.assertEqual(([name for name, _ in result.failed], len(result.made)), (["general"], 1))
		self.assertEqual(len((await self.restore(snapshot)).made), 1, "it can be tried again")

	async def test_a_setting_that_discord_no_longer_takes(self) :
		self.server.channel(GENERAL).topic = "Hi"
		snapshot = self.take()
		await self.delete(GENERAL)
		self.refuse["general"] = [http_error(400)]
		result = await self.restore(snapshot)
		self.assertNotIn("topic", self.created[-1])
		self.assertIn(Target(ROLE, GUILD), Overrides.read(self.one("general")))
		self.assertIn("without some of its settings", result.text)

	async def test_without_community(self) :
		self.server.add(discord.TextChannel, 201, "news", 5)
		self.server.add(discord.StageChannel, 202, "stage", 13)
		snapshot = self.take()
		await self.delete(201, 202)
		self.guild.features = []
		self.refuse["stage"] = [http_error(400), http_error(400)]
		with self.assertLogs(level="WARNING") :
			result = await self.restore(snapshot)
		self.assertEqual(self.one("news").type, discord.ChannelType.text)
		self.assertIn("**stage**: Discord refused it", result.text)
		self.assertIn("Community", result.text)

	async def test_discords_limits(self) :
		snapshot = self.take()
		await self.delete(SYNCED, GENERAL, VOICE)
		for i in range(50) :
			self.server.add(discord.TextChannel, 5000 + i, f"room-{i}", 0, parent=CATEGORY)
		with patch.object(ChannelRestore, "MAX_CHANNELS", len(self.guild.channels) + 2) :
			result = await self.restore(snapshot)
		self.assertEqual((len(result.made), len(result.failed)), (2, 1))
		self.assertIn("the most Discord allows", result.failed[0][1])
		self.assertIsNone(self.one("synced").category_id)
		self.assertIn("isn't in its category", result.text)

	async def test_an_emoji_and_a_bitrate_that_are_gone(self) :
		snapshot = self.take()
		snapshot.channels[FORUM]["tags"][0] |= {"emoji_id" : 55, "emoji_name" : None}
		snapshot.channels[VOICE]["settings"]["bitrate"] = 384000
		await self.delete(FORUM, VOICE)
		await self.restore(snapshot)
		self.assertEqual(self.one("help").available_tags[0].emoji, None)
		self.assertEqual(self.one("Voice").bitrate, 96000, self.created)

	async def test_in_panic_mode_they_are_locked_and_open_afterwards(self) :
		snapshot = self.take()
		await self.delete(GENERAL)
		await self.settled(Panic.on(self.guild, OWNER))
		result = await self.restore(snapshot)
		channel = self.one("general")
		self.assertFalse(channel.permissions_for(self.member(OTHER)).send_messages)
		self.assertIn("I locked them too", result.text)
		await self.settled(Panic.off(self.guild, OWNER))
		self.assertEqual(Overrides.read(channel), BEFORE[GENERAL])

	async def test_the_log_has_no_names_of_what_did_not_come_back(self) :
		text = entries.channels_restored(OWNER, [5], 2).text
		self.assertIn("<#5>", text)
		self.assertIn("2 couldn't be restored", text)

	async def test_the_server_log_leaves_them_to_that_entry(self) :
		entry = lambda reason : SimpleNamespace(action=AuditLogAction.channel_create, reason=reason)
		snapshot = self.take()
		await self.delete(GENERAL)
		await self.restore(snapshot)
		self.assertFalse(AuditLogs._worth_logging(entry(self.created[0]["reason"])))
		self.assertTrue(AuditLogs._worth_logging(entry(None)))


class TestAntiNuke(SnapshotCase) :
	"""The snapshot and the button in an attack."""

	async def attack(self, *channel_ids) :
		await self.delete(*channel_ids)
		await self.happens(*[AuditLogAction.channel_delete] * len(channel_ids))

	def button(self) -> discord.ui.Item | None :
		views = [call.args[2] for call in self.alerts.call_args_list if len(call.args) > 2 and call.args[2]]
		return next((item for view in views for item in view().children if isinstance(item, RestoreChannelsButton)), None)

	async def test_everything_that_was_deleted_can_come_back(self) :
		await self.attack(CATEGORY, SYNCED, GENERAL)
		button = self.button()
		snapshot = ServerSnapshots.read(self.guild, button.snapshot_id)
		self.assertEqual(snapshot.reason, Snapshots.ANTI_NUKE)
		self.assertEqual({saved["id"] for saved in ServerSnapshots.deleted(self.guild, snapshot)}, {CATEGORY, SYNCED, GENERAL})
		await self.restore(snapshot)
		self.assertEqual(self.one("synced").category_id, self.one("Area").id)

	async def test_the_roles_are_taken_first(self) :
		order = []

		async def edit_member(*args, **options) :
			order.append("roles")
			return await self.edit_member(*args, **options)

		self.server.state.http.edit_member.side_effect = edit_member
		with patch.object(ServerSnapshots, "before_acting", side_effect=lambda *_ : order.append("snapshot")) :
			await self.attack(CATEGORY, SYNCED, GENERAL)
		self.assertEqual(order, ["roles", "snapshot"])

	async def test_it_goes_on_without_a_snapshot(self) :
		with patch.object(ServerSnapshots, "take", side_effect=DOWN), self.assertLogs(level="ERROR") :
			await self.attack(CATEGORY, SYNCED, GENERAL)
		self.assertEqual(self.roles(), set())
		self.assertIsNone(self.button())
		self.assertIn("/snapshot restore", self.alert())

	async def test_no_button_when_no_channel_was_deleted(self) :
		await self.happens(*[AuditLogAction.ban] * 5)
		self.assertIsNone(self.button())

	async def test_panic_mode_comes_after_the_snapshot(self) :
		self.setting(AntiNuke.RESPONSE_KEYS[AntiNuke.Threat.CHANNEL_DELETE], "panic")
		await self.attack(CATEGORY, SYNCED, FORUM)
		snapshot = ServerSnapshots.read(self.guild, self.button().snapshot_id)
		self.assertEqual(snapshot.overrides(GENERAL), BEFORE[GENERAL])

	async def test_what_the_bot_makes_is_no_attack(self) :
		await self.happens(*[AuditLogAction.channel_delete] * 9, by=BOT)
		self.alerts.assert_not_called()


class TestAsking(SnapshotCase) :
	"""/snapshot, and the button."""

	def command(self, name) :
		return next(c for c in self.cog.walk_app_commands() if c.qualified_name == name)

	async def allowed(self, user_id) -> bool :
		try :
			return await self.command("snapshot restore")._check_can_run(self.interaction(user_id))
		except discord.app_commands.AppCommandError :
			return False

	async def test_only_who_could_manage_every_channel(self) :
		self.assertEqual([await self.allowed(user) for user in (OWNER, ADMIN, MOD, OTHER)], [True, True, False, False])
		self.staff_group(scopes=StaffScopes.RESTORE_ROLES)
		self.assertEqual([await self.allowed(user) for user in (ADMIN, MOD)], [True, False])
		self.staff_group(scopes=StaffScopes.RESTORE_CHANNELS)
		self.assertTrue(await self.allowed(MOD))

	async def test_the_list(self) :
		with self.subTest("none yet") :
			self.assertIn("no copies yet", (await self.run_command("snapshot list")).replies[0])
		self.take()
		await self.delete(GENERAL)
		self.take(Snapshots.ANTI_NUKE)
		text = (await self.run_command("snapshot list")).replies[0]
		self.assertIn("daily: 5 channels, 1 deleted since", text)
		self.assertIn("anti-nuke: 5 channels, 1 deleted since", text)

	async def test_the_choices_are_only_for_who_may(self) :
		self.take()
		from modules.Safety import _snapshots
		self.assertEqual(len(await _snapshots(self.interaction(OWNER), "")), 1)
		self.assertEqual(await _snapshots(self.interaction(OTHER), ""), [])

	async def test_restore_shows_first_and_then_does_it(self) :
		self.take()
		await self.delete(GENERAL)
		self.take()  # the newest has nothing to restore, so the one before it is used
		interaction = await self.run_command("snapshot restore", user_id=OWNER)
		self.assertIn("**general**", interaction.replies[0])
		self.assertEqual(self.created, [])
		view = interaction.views[0]
		self.assertFalse(await view.interaction_check(self.interaction(ADMIN)), "only who asked")
		click = self.interaction(OWNER)
		await self.settled(view.confirm.callback(click))
		self.one("general")
		self.assertIn("Restored 1 channel", click.edits[-1])
		await view.confirm.callback(self.interaction(OWNER))
		self.assertEqual(len(self.created), 1, "a double click")

	async def test_someone_who_lost_their_access_meanwhile(self) :
		view = ConfirmRestore(ADMIN, self.guild, self.take())
		self.assertTrue(await view.interaction_check(self.interaction(ADMIN)))
		self.server.add_member(ADMIN, [MEMBERS])
		self.assertFalse(await view.interaction_check(self.interaction(ADMIN)))

	async def test_the_preview_says_what_is_in_the_way(self) :
		self.server.set(GENERAL, {Target(ROLE, GUILD) : Override(deny=bits("priority_speaker"))})
		self.guild.get_role(BOT_ROLE)._permissions &= ~bits("priority_speaker")
		self.take()
		await self.delete(GENERAL)
		text = (await self.run_command("snapshot restore")).replies[0]
		self.assertIn("1 of them can't come back yet", text)
		self.assertIn("**Priority Speaker**", text)

	async def test_nothing_to_restore(self) :
		snapshot = self.take()
		self.assertIn("None of the copies", (await self.run_command("snapshot restore")).replies[0])
		self.assertIn("still there", (await self.run_command("snapshot restore", str(snapshot.id))).replies[0])
		for typed in ("x", "999999", "9" * 30) :
			self.assertIn("don't have that copy", (await self.run_command("snapshot restore", typed)).replies[0])

	async def test_the_button_after_a_restart_in_a_dm(self) :
		snapshot = self.take(Snapshots.ANTI_NUKE)
		await self.delete(GENERAL)
		item = alert_view(GUILD, None, snapshot.id).children[0]
		match = RestoreChannelsButton.__discord_ui_compiled_template__.fullmatch(item.custom_id)
		button = await RestoreChannelsButton.from_custom_id(None, None, match)
		for user_id, answer in ((OWNER, "**general**"), (OTHER, "Ask an Administrator"), (123456, "Ask an Administrator")) :
			click = self.interaction(OWNER)
			click.user, click.guild, click.channel = SimpleNamespace(id=user_id), None, None
			click.client = SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None)
			await button.callback(click)
			with self.subTest(user=user_id) :
				self.assertIn(answer, click.replies[0])


if __name__ == "__main__" :
	unittest.main()
