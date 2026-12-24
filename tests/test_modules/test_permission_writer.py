"""Tests for the permission writer (classes/permissions, classes/safety/Snapshots.py, overhaul item 14-1).

Changes the bot can't make are refused before anything happens, the preview matches what is applied, and every change
is saved first, logged and recognised as the bot's own, also when it fails halfway.
The server is made of real discord.py objects, so permissions are worked out by discord.py; only the call to Discord
is faked. Runs against the test database, and the queue is drained by hand.
"""
import asyncio
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import ChannelSnapshots, PermissionChanges, create_bot_database, drop_bot_database

create_bot_database()

from classes.kernel.Queue import FASTLANE_LIMIT, Queue  # noqa: E402
from classes.permissions import Dangerous, Overrides, Roles, Writer  # noqa: E402
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits  # noqa: E402
from classes.permissions.Writer import ChangeRefused, PermissionWriter, change, changes_to_match  # noqa: E402
from classes.safety import Snapshots  # noqa: E402
from classes.support import RetentionPolicy  # noqa: E402
from database.exceptions.CommitError import CommitError  # noqa: E402
from database.transactions.PermissionChangeTransactions import PermissionChangeTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.SnapshotTransactions import SnapshotTransactions  # noqa: E402

GUILD, BOT, STAFF = 1401, 1, 2
BOT_ROLE, MEMBERS, HIGH, BOOSTERS, ADMINS = 11, 12, 13, 14, 15
CATEGORY, SYNCED, GENERAL, VOICE, FORUM = 100, 101, 102, 103, 104
SEND, VIEW = bits("send_messages"), bits("view_channel")
BASE = bits("view_channel", "send_messages", "connect", "manage_channels", "manage_roles", "read_message_history")
# A permission Discord added after this discord.py version.
UNKNOWN = 1 << 60
READ_ONLY = Override(deny=SEND)
EVERYONE = Target(ROLE, GUILD)


def http_error(status: int, kind=discord.HTTPException) :
	return kind(SimpleNamespace(status=status, reason="no"), {"code" : 50013, "message" : "no"})


class Server :
	"""A server made of real discord.py objects, with a fake for the one call the writer makes."""

	def __init__(self, bot_permissions=BASE) :
		self.state = MagicMock()
		self.state.http.edit_channel = AsyncMock(side_effect=self.edit)
		self.state.member_cache_flags = discord.MemberCacheFlags.all()
		self.errors = {}  # channel id: the error Discord gives
		self.order = []
		self.reasons = []
		self.guild = discord.Guild(state=self.state, data={"id" : GUILD, "name" : "Test", "owner_id" : 999, "roles" : [
			self.role(GUILD, "@everyone", 0, bits("view_channel", "send_messages", "connect")),
			self.role(MEMBERS, "Members", 1, 0), self.role(BOOSTERS, "Boosters", 2, 0, managed=True),
			self.role(ADMINS, "Admins", 3, bits("administrator")), self.role(BOT_ROLE, "Bot", 5, bot_permissions),
			self.role(HIGH, "High", 9, 0)]})
		self.state.user.id = self.state.self_id = BOT
		self.add_member(BOT, [BOT_ROLE])
		self.add_member(STAFF, [MEMBERS])
		self.add(discord.CategoryChannel, CATEGORY, "Area", 4)
		self.add(discord.TextChannel, SYNCED, "synced", 0, parent=CATEGORY)
		self.add(discord.TextChannel, GENERAL, "general", 0)
		self.add(discord.VoiceChannel, VOICE, "Voice", 2)
		self.add(discord.ForumChannel, FORUM, "help", 15, available_tags=[
			{"id" : "7", "name" : "Solved", "moderated" : True, "emoji_id" : None, "emoji_name" : "✅"}])

	@staticmethod
	def role(role_id, name, position, permissions, managed=False) :
		return {"id" : role_id, "name" : name, "position" : position, "permissions" : str(permissions), "color" : 0,
		        "colors" : {"primary_color" : 0, "secondary_color" : None, "tertiary_color" : None}, "hoist" : False,
		        "managed" : managed, "mentionable" : False, "flags" : 0}

	def add_member(self, user_id, roles) :
		self.state.store_user = lambda data, **_ : discord.User(state=self.state, data=data)
		member = discord.Member(guild=self.guild, state=self.state, data={
			"user" : {"id" : user_id, "username" : f"user{user_id}", "discriminator" : "0", "avatar" : None},
			"roles" : roles, "joined_at" : None, "deaf" : False, "mute" : False, "flags" : 0})
		self.guild._add_member(member)

	def add(self, kind, channel_id, name, channel_type, parent=None, **data) :
		channel = kind(state=self.state, guild=self.guild, data={
			"id" : channel_id, "name" : name, "type" : channel_type, "position" : 0, "parent_id" : parent,
			"permission_overwrites" : [], "bitrate" : 64000, "user_limit" : 0} | data)
		self.guild._add_channel(channel)
		return channel

	async def edit(self, channel_id, *, permission_overwrites, reason) :
		"""Discord's side: saves the overrides and passes a category's change on to its synced channels."""
		await asyncio.sleep(0)
		if channel_id in self.errors :
			raise self.errors[channel_id]
		self.order.append(channel_id)
		self.reasons.append(reason)
		data = {"permission_overwrites" : permission_overwrites}
		channel = self.guild.get_channel(channel_id)
		if isinstance(channel, discord.CategoryChannel) :
			for follower in Overrides.followers(channel) :
				follower._fill_overwrites(data)
		return data

	def set(self, channel_id, overrides) :
		self.guild.get_channel(channel_id)._fill_overwrites({"permission_overwrites" : Overrides.payload(overrides)})

	def get(self, channel_id) :
		return Overrides.read(self.guild.get_channel(channel_id))

	def channel(self, channel_id) :
		return self.guild.get_channel(channel_id)

	def many(self, count) :
		return [self.add(discord.TextChannel, 1000 + i, f"room-{i}", 0) for i in range(count)]


class WriterTestCase(unittest.IsolatedAsyncioTestCase) :
	"""A server, its row in the database, and an empty queue."""

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(GUILD, "owner", "Test", 5, None)
		self.server = Server()
		self.guild = self.server.guild
		Queue().clear()
		# Changes that earlier tests left unfinished: the new database gives out the same ids again.
		Writer._jobs.clear()
		Writer._running.clear()
		log = patch.object(Writer.LogRouter, "post")
		self.log = log.start()
		self.addCleanup(log.stop)

	def tearDown(self) :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		drop_bot_database()

	def writer(self, *channels, after=READ_ONLY, target=EVERYONE, kind=Writer.SET, run_by=STAFF) :
		changes = [change(self.server.channel(i), target, after) for i in channels]
		return PermissionWriter(self.guild, changes, kind, run_by, "Read-only")

	async def finish(self, job) :
		"""Runs the queue until the job and its log entry are done."""
		async def drain() :
			while not Queue().empty() or not job._done.is_set() :
				await Queue().start()
				await asyncio.sleep(0)
		await asyncio.wait_for(drain(), 20)
		return await job.wait()

	def row(self, job) -> PermissionChanges :
		return PermissionChangeTransactions().get(GUILD, job.outcome.change_id)

	def rows(self, table=PermissionChanges) -> int :
		with SnapshotTransactions().createsession() as session :
			return session.query(table).count()


class TestRefused(WriterTestCase) :

	def weak(self, *lost) :
		self.server = Server(BASE & ~bits(*lost))
		self.guild = self.server.guild

	async def refused(self, writer) :
		"""The change is refused by start() too, and nothing was saved, queued or sent."""
		with self.assertRaises(ChangeRefused) as error :
			writer.start()
		self.assertEqual((self.rows(), self.rows(ChannelSnapshots), Queue().empty()), (0, 0, True))
		self.server.state.http.edit_channel.assert_not_called()
		return error.exception.problems

	async def test_nothing_wrong(self) :
		self.assertEqual(self.writer(GENERAL, CATEGORY, VOICE).problems(), [])

	async def test_missing_manage_roles_and_manage_channels(self) :
		self.weak("manage_roles", "manage_channels")
		problem, = await self.refused(self.writer(GENERAL))
		self.assertEqual(set(problem.missing), {"manage_roles", "manage_channels"})

	async def test_a_permission_the_bot_doesnt_have_cant_be_changed(self) :
		mention = bits("mention_everyone")
		for after in (Override(allow=mention), Override(deny=mention)) :
			problem, = await self.refused(self.writer(GENERAL, after=after))
			self.assertEqual(problem.missing, ("mention_everyone",))

	async def test_only_changed_permissions_count(self) :
		self.server.set(GENERAL, {EVERYONE : Override(deny=bits("mention_everyone"))})
		after = self.server.get(GENERAL)[EVERYONE].merge(deny=SEND)
		self.assertEqual(self.writer(GENERAL, after=after).problems(), [])

	async def test_manage_permissions_in_the_channel_lifts_that_rule(self) :
		self.server.set(GENERAL, {Target(ROLE, BOT_ROLE) : Override(allow=bits("manage_roles"))})
		self.assertEqual(self.writer(GENERAL, after=Override(allow=bits("mention_everyone"))).problems(), [])

	async def test_a_permission_from_the_category_counts(self) :
		self.server.set(CATEGORY, {Target(ROLE, BOT_ROLE) : Override(allow=bits("mention_everyone"))})
		self.assertEqual(self.writer(SYNCED, after=Override(allow=bits("mention_everyone"))).problems(), [])

	async def test_voice_channels_need_connect(self) :
		self.server.set(VOICE, {Target(MEMBER, BOT) : Override(deny=bits("connect"))})
		problem, = await self.refused(self.writer(VOICE))
		self.assertEqual(problem.missing, ("connect",))

	async def test_locking_itself_out_is_refused(self) :
		problem, = await self.refused(self.writer(GENERAL, after=Override(deny=VIEW)))
		self.assertIn("lock", problem.reason)
		# With its own access kept, hiding the channel is fine.
		self.server.set(GENERAL, {Target(ROLE, BOT_ROLE) : Override(allow=VIEW)})
		self.assertEqual(self.writer(GENERAL, after=Override(deny=VIEW)).problems(), [])

	async def test_an_administrator_can_do_everything(self) :
		self.server = Server(bits("administrator"))
		self.guild = self.server.guild
		self.server.set(GENERAL, {EVERYONE : Override(deny=VIEW)})
		self.assertEqual(self.writer(GENERAL, after=Override(deny=VIEW | bits("mention_everyone"))).problems(), [])

	async def test_one_blocked_channel_refuses_the_whole_change(self) :
		self.server.set(VOICE, {EVERYONE : Override(deny=bits("connect"))})
		await self.refused(self.writer(GENERAL, VOICE))

	async def test_changed_since_the_preview(self) :
		writer = self.writer(GENERAL)
		self.server.set(GENERAL, {EVERYONE : Override(allow=SEND)})
		problem, = await self.refused(writer)
		self.assertIn("since the preview", problem.reason)

	async def test_a_deleted_channel(self) :
		writer = self.writer(GENERAL)
		self.guild._remove_channel(self.server.channel(GENERAL))
		problem, = await self.refused(writer)
		self.assertIn("no longer exists", problem.reason)

	async def test_no_change_without_a_saved_record(self) :
		"""The database refusing the snapshot or the record stops the change before it starts."""
		ServerTransactions().delete_permanent(GUILD)  # both rows need the server's row
		with self.assertLogs(level="WARNING"), self.assertRaises(CommitError) :
			self.writer(GENERAL).start()
		ServerTransactions().add(GUILD, "owner", "Test", 5, None)
		with patch.object(PermissionChangeTransactions, "commit", lambda _, session : session.rollback()), \
				self.assertRaises(CommitError) :
			self.writer(GENERAL).start()
		self.assertTrue(Queue().empty())
		self.server.state.http.edit_channel.assert_not_called()


class TestReport(WriterTestCase) :

	def interaction(self, done=False) :
		return SimpleNamespace(guild=self.guild, followup=SimpleNamespace(send=AsyncMock()),
		                       response=SimpleNamespace(is_done=lambda : done, send_message=AsyncMock()))

	async def test_missing_permissions_use_the_permission_notice(self) :
		problems = [Writer.Problem(self.server.channel(GENERAL), "x", ("manage_roles",))]
		interaction = self.interaction()
		with patch.object(Writer.PermissionNotice, "respond", AsyncMock()) as respond, \
				patch.object(Writer.PermissionNotice, "notify", AsyncMock()) as notify :
			await Writer.report_problems(self.guild, problems, interaction)
			respond.assert_awaited_once_with(interaction, missing=["manage_roles"], channel=self.server.channel(GENERAL),
			                                 purpose="change channel permissions")
			notify.assert_not_called()
			await Writer.report_problems(self.guild, problems)
			notify.assert_awaited_once()

	async def test_other_problems_are_answered_privately(self) :
		problems = [Writer.Problem(self.server.channel(GENERAL), "it is gone")]
		first, later = self.interaction(), self.interaction(done=True)
		await Writer.report_problems(self.guild, problems, first)
		await Writer.report_problems(self.guild, problems, later)
		for call in (first.response.send_message.await_args, later.followup.send.await_args) :
			self.assertIn("it is gone", call.args[0])
			self.assertTrue(call.kwargs["ephemeral"])


class TestPreviewAndApply(WriterTestCase) :

	async def test_the_preview_matches_what_is_applied(self) :
		self.server.set(GENERAL, {Target(ROLE, MEMBERS) : Override(allow=SEND)})
		changes = [change(self.server.channel(GENERAL), self.guild.get_role(MEMBERS), Override(deny=SEND)),
		           change(self.server.channel(GENERAL), self.guild.default_role, READ_ONLY),
		           change(self.server.channel(VOICE), self.guild.get_member(STAFF), Override(allow=VIEW)),
		           change(self.server.channel(FORUM), EVERYONE, Override())]  # already so: no change
		writer = PermissionWriter(self.guild, changes, Writer.SET, STAFF, "Read-only")
		preview = writer.preview()
		self.assertEqual((preview.channels, preview.overrides, preview.followers), (2, 3, 0))
		self.assertIn("**3 overrides** in **2 channels**", preview.text)
		self.assertIn(f"- <#{GENERAL}>, Members: deny Send Messages", preview.text)
		self.assertIn(f"- <#{GENERAL}>, everyone: deny Send Messages", preview.text)
		self.assertIn(f"- <#{VOICE}>, user2: allow View Channel", preview.text)
		outcome = await self.finish(writer.start())
		self.assertEqual(sorted(self.server.order), [GENERAL, VOICE], "one call per channel, only the previewed ones")
		self.assertEqual(self.server.get(GENERAL), {Target(ROLE, MEMBERS) : Override(deny=SEND), EVERYONE : READ_ONLY})
		self.assertEqual(self.server.get(VOICE), {Target(MEMBER, STAFF) : Override(allow=VIEW)})
		self.assertEqual(outcome.text, "Read-only: 2 of 2 channels changed.")

	async def test_the_request_to_discord(self) :
		"""discord.py's own HTTP client, up to the request itself."""
		http = discord.http.HTTPClient(asyncio.get_running_loop())
		sent = {"permission_overwrites" : Overrides.payload({EVERYONE : READ_ONLY})}
		self.server.state.http = http
		with patch.object(http, "request", AsyncMock(return_value=sent)) as request :
			await self.finish(self.writer(GENERAL).start())
		self.assertEqual((request.call_args.args[0].method, request.call_args.args[0].path), ("PATCH", "/channels/{channel_id}"))
		self.assertEqual(request.call_args.kwargs["json"], sent)
		self.assertEqual(sent["permission_overwrites"], [{"id" : str(GUILD), "type" : 0, "allow" : "0", "deny" : str(SEND)}])

	async def test_nothing_to_change(self) :
		writer = self.writer(GENERAL, after=Override())
		self.assertIn("Nothing would change", writer.preview().text)
		outcome = await self.finish(writer.start())
		self.assertEqual((outcome.text, outcome.change_id), ("Read-only: nothing had to change.", None))
		self.assertEqual(self.rows(), 0)

	async def test_the_preview_warns_about_powerful_permissions(self) :
		self.server = Server(BASE | bits("manage_webhooks"))
		self.guild = self.server.guild
		preview = self.writer(GENERAL, after=Override(allow=bits("manage_webhooks"))).preview()
		self.assertEqual(preview.dangerous, ["manage_webhooks"])
		self.assertIn("Manage Webhooks", preview.text)

	async def test_long_previews_show_examples(self) :
		self.server.many(8)
		preview = self.writer(*range(1000, 1008)).preview()
		self.assertEqual(len(preview.examples), Writer.PREVIEW_EXAMPLES)
		self.assertIn("and 3 more", preview.text)

	async def test_names_cant_ping(self) :
		self.guild.get_role(MEMBERS).name = "@everyone **x**"
		text = self.writer(GENERAL, target=self.guild.get_role(MEMBERS)).preview().text
		self.assertNotIn("@everyone", text)

	async def test_other_overrides_and_unknown_permissions_stay(self) :
		kept = {Target(ROLE, MEMBERS) : Override(allow=UNKNOWN | VIEW), Target(MEMBER, 555) : Override(deny=VIEW)}
		self.server.set(GENERAL, kept | {EVERYONE : Override(allow=UNKNOWN)})
		after = self.server.get(GENERAL)[EVERYONE].merge(deny=SEND)
		await self.finish(self.writer(GENERAL, after=after).start())
		self.assertEqual(self.server.get(GENERAL), kept | {EVERYONE : Override(allow=UNKNOWN, deny=SEND)})

	async def test_categories_go_last_and_synced_channels_are_saved_too(self) :
		second = self.server.add(discord.TextChannel, 105, "also-synced", 0, parent=CATEGORY)
		category, synced = self.server.channel(CATEGORY), self.server.channel(SYNCED)
		changes = [change(category, EVERYONE, READ_ONLY), change(synced, EVERYONE, Override(allow=SEND))]
		writer = PermissionWriter(self.guild, changes, Writer.COPY, STAFF, "Copied")
		self.assertEqual(writer.preview().followers, 1)
		job = writer.start()
		await self.finish(job)
		self.assertEqual(self.server.order, [SYNCED, CATEGORY])
		self.assertEqual(self.server.get(SYNCED), {EVERYONE : Override(allow=SEND)}, "the category didn't undo it")
		self.assertEqual(Overrides.read(second), {EVERYONE : READ_ONLY})
		saved = Snapshots.read(GUILD, self.row(job).snapshot_id)
		self.assertEqual(set(saved.channels), {CATEGORY, SYNCED, second.id})

	async def test_the_snapshot_brings_everything_back(self) :
		self.server = Server(BASE | UNKNOWN)
		self.guild = self.server.guild
		before = {EVERYONE : Override(allow=SEND), Target(ROLE, MEMBERS) : Override(deny=UNKNOWN)}
		self.server.set(GENERAL, before)
		changes = changes_to_match(self.server.channel(GENERAL), {EVERYONE : READ_ONLY})
		self.assertEqual(len(changes), 2)
		job = PermissionWriter(self.guild, changes, Writer.LOCK, STAFF, "Locked").start(urgent=True)
		await self.finish(job)
		self.assertEqual(self.server.get(GENERAL), {EVERYONE : READ_ONLY})
		saved = Snapshots.read(GUILD, self.row(job).snapshot_id).overrides(GENERAL)
		self.assertEqual(saved, before)
		back = PermissionWriter(self.guild, changes_to_match(self.server.channel(GENERAL), saved), Writer.UNDO, STAFF, "Undo")
		await self.finish(back.start())
		self.assertEqual(self.server.get(GENERAL), before)

	async def test_roles_that_are_gone_arent_put_back(self) :
		self.assertEqual(changes_to_match(self.server.channel(GENERAL), {Target(ROLE, 777) : READ_ONLY}), [])


class TestRecord(WriterTestCase) :

	async def test_saved_before_the_first_write(self) :
		self.server.set(GENERAL, {EVERYONE : Override(allow=SEND)})
		job = self.writer(GENERAL, kind=Writer.TEMPLATE).start()
		row = self.row(job)  # nothing ran yet: this is what's left if the bot stops now
		self.server.state.http.edit_channel.assert_not_called()
		self.assertEqual((row.server_id, row.run_by, row.kind, row.undone_at), (GUILD, STAFF, "template", None))
		self.assertEqual(row.summary, "Read-only: started on 1 channel, not finished.")
		saved = Snapshots.read(GUILD, row.snapshot_id)
		self.assertEqual((saved.reason, saved.overrides(GENERAL)), ("permission change", {EVERYONE : Override(allow=SEND)}))
		await self.finish(job)
		self.assertEqual(self.row(job).summary, "Read-only: 1 of 1 channel changed.")

	async def test_logged_with_who_ran_it(self) :
		await self.finish(self.writer(GENERAL).start())
		self.log.assert_called_once()
		guild, category, entry = self.log.call_args.args
		self.assertEqual((guild, category), (self.guild, Writer.LogCategory.MODERATION))
		self.assertIn(f"<@{STAFF}> changed channel permissions. Read-only: 1 of 1 channel changed.", entry.text)
		self.assertIn(f"run by {STAFF}", self.server.reasons[0])
		await self.finish(self.writer(VOICE, run_by=None).start())
		self.assertIn(Writer.BOT_NAME, self.log.call_args.args[2].text)

	async def test_a_failure_halfway_is_recorded(self) :
		for error, reason in ((http_error(403, discord.Forbidden), "doesn't allow"), (http_error(500), "error (500)"),
		                      (http_error(404, discord.NotFound), "no longer exists"), (RuntimeError("x"), "unexpected")) :
			with self.subTest(reason) :
				self.server = Server()
				self.guild = self.server.guild
				self.server.errors = {VOICE : error}
				job = self.writer(GENERAL, VOICE, FORUM).start()
				outcome = await self.finish(job)
				self.assertEqual(outcome.changed, [GENERAL, FORUM], "the others still go on")
				self.assertEqual([channel.id for channel, _ in outcome.failed], [VOICE])
				row = self.row(job)
				self.assertIn("2 of 3 channels changed. Not changed: #Voice (", row.summary)
				self.assertIn(reason, row.summary)
				self.assertIn(row.summary, self.log.call_args.args[2].text)
				self.assertEqual(set(Snapshots.read(GUILD, row.snapshot_id).channels), {GENERAL, VOICE, FORUM})

	async def test_the_bot_stopping_halfway_leaves_a_record(self) :
		job = self.writer(GENERAL, VOICE).start()
		await Queue().start()
		for task in Queue().get_queue_items() :  # a restart empties the queue
			task.close()
		Queue().clear()
		self.assertEqual(self.server.order, [GENERAL])
		row = self.row(job)
		self.assertIn("started on 2 channels, not finished", row.summary)
		self.assertEqual(Snapshots.read(GUILD, row.snapshot_id).overrides(GENERAL), {})

	async def test_the_database_failing_at_the_end_keeps_the_record(self) :
		job = self.writer(GENERAL).start()
		with patch.object(PermissionChangeTransactions, "set_summary", side_effect=RuntimeError("away")), \
				self.assertLogs(level="ERROR") :
			await self.finish(job)
		self.assertIn("not finished", self.row(job).summary)

	async def test_a_write_that_hangs_is_recorded_and_the_rest_goes_on(self) :
		normal = self.server.edit

		async def slow(channel_id, **options) :
			if channel_id == GENERAL :
				await asyncio.sleep(60)
			return await normal(channel_id, **options)

		self.server.state.http.edit_channel.side_effect = slow
		job = self.writer(GENERAL, VOICE).start()
		with patch("classes.kernel.Queue.TASK_TIMEOUT", 0.05), self.assertLogs(level="ERROR") :
			outcome = await self.finish(job)
		self.assertEqual(outcome.changed, [VOICE])
		self.assertIn("too long", self.row(job).summary)

	async def test_someone_elses_change_meanwhile_is_left_alone(self) :
		job = self.writer(GENERAL, VOICE).start()
		self.server.set(VOICE, {EVERYONE : Override(deny=VIEW)})
		outcome = await self.finish(job)
		self.assertEqual(self.server.get(VOICE), {EVERYONE : Override(deny=VIEW)})
		self.assertIn("someone else", outcome.text)

	async def test_two_changes_to_one_channel_keep_both(self) :
		first = self.writer(GENERAL).start(urgent=True)
		second = self.writer(GENERAL, target=self.guild.get_role(MEMBERS)).start(urgent=True)
		await self.finish(first)
		await self.finish(second)
		self.assertEqual(self.server.get(GENERAL), {EVERYONE : READ_ONLY, Target(ROLE, MEMBERS) : READ_ONLY})

	async def test_own_changes_are_recognised(self) :
		def entry(user_id) :
			return SimpleNamespace(user_id=user_id, guild=self.guild)

		self.assertTrue(Writer.is_own_change(entry(BOT)))
		self.assertFalse(Writer.is_own_change(entry(STAFF)))
		self.assertFalse(Writer.is_own_change(entry(None)))


class TestLanes(WriterTestCase) :

	async def test_small_changes_go_first(self) :
		self.writer(GENERAL).start()
		self.assertEqual((len(Queue().high_priority_queue), len(Queue().normal_priority_queue)), (1, 0))

	async def test_big_changes_share_the_normal_lane_and_show_progress(self) :
		self.server.many(25)
		progress = AsyncMock()
		job = self.writer(*range(1000, 1025)).start(progress=progress)
		other = AsyncMock()
		self.assertEqual((len(Queue().high_priority_queue), len(Queue().normal_priority_queue)), (0, 1))
		Queue().add(other(), 1)
		await Queue().start()
		await Queue().start()
		other.assert_awaited_once()
		self.assertEqual(len(self.server.order), 1, "one channel per turn")
		await self.finish(job)
		self.assertEqual([call.args[0] for call in progress.await_args_list],
		                 ["Changing permissions: 10 of 25 channels done.", "Changing permissions: 20 of 25 channels done.",
		                  "Read-only: 25 of 25 channels changed."])

	async def test_a_failing_progress_message_doesnt_stop_it(self) :
		self.server.many(12)
		outcome = await self.finish(self.writer(*range(1000, 1012)).start(progress=AsyncMock(side_effect=http_error(404))))
		self.assertEqual(len(outcome.changed), 12)

	async def test_urgent_uses_the_fastlane_and_leaves_room(self) :
		self.server.many(30)
		job = self.writer(*range(1000, 1030), CATEGORY, kind=Writer.PANIC, run_by=None).start(urgent=True)
		self.assertTrue(Queue().empty(), "nothing waits in the queue")
		busiest = 0
		while not job._done.is_set() :
			busiest = max(busiest, Queue().fastlane_active)
			await asyncio.sleep(0)
		self.assertEqual(len(job.outcome.changed), 31)
		self.assertEqual(busiest, Writer.URGENT_AT_ONCE)
		self.assertLess(busiest, FASTLANE_LIMIT)
		self.assertEqual(self.server.order[-1], CATEGORY)

	async def test_urgent_skips_blocked_channels_and_reports_them(self) :
		self.server.set(VOICE, {EVERYONE : Override(deny=bits("connect"))})
		job = self.writer(GENERAL, VOICE, after=Override(deny=SEND)).start(urgent=True, skip_blocked=True)
		outcome = await self.finish(job)
		self.assertEqual(outcome.changed, [GENERAL])
		self.assertIn("1 of 2 channels changed. Not changed: #Voice (", self.row(job).summary)

	async def test_skipping_every_channel_is_a_refusal(self) :
		self.server.set(VOICE, {EVERYONE : Override(deny=bits("connect"))})
		with self.assertRaises(ChangeRefused) :
			self.writer(VOICE).start(urgent=True, skip_blocked=True)


class TestQueueEmptied(WriterTestCase) :

	async def restart_queue(self) :
		from tasks.QueueTask import QueueTask
		cog = QueueTask.__new__(QueueTask)
		cog.queue = MagicMock()
		with patch("tasks.QueueTask.send_response", AsyncMock()) :
			await QueueTask.restart_queue.callback(cog, MagicMock(), empty=True)

	async def test_a_change_ends_when_the_queue_is_emptied(self) :
		"""/restart_queue empty:True threw its turn away, and it stayed "still being made" until a restart."""
		job = self.writer(GENERAL, VOICE, CATEGORY).start()
		await Queue().start()
		with warnings.catch_warnings() :
			warnings.simplefilter("ignore", RuntimeWarning)  # the turn that never ran
			await self.restart_queue()
		outcome = await asyncio.wait_for(job.wait(), 1)
		self.assertEqual((outcome.changed, [channel.id for channel, _ in outcome.failed]), ([GENERAL], [VOICE, CATEGORY]))
		self.assertFalse(Writer.is_running(outcome.change_id))
		self.assertIn("1 of 3 channels changed", self.row(job).summary)
		self.assertIn("the queue was emptied", self.row(job).summary)
		self.assertEqual(Writer.queue_emptied(), 0)

	async def test_an_urgent_change_goes_on(self) :
		job = self.writer(GENERAL, VOICE).start(urgent=True)
		await self.restart_queue()
		self.assertEqual(len((await self.finish(job)).changed), 2)


class TestSnapshots(WriterTestCase) :

	async def test_round_trip(self) :
		self.server.set(SYNCED, {Target(MEMBER, STAFF) : Override(VIEW, SEND)})
		snapshot_id = Snapshots.take(self.guild, self.guild.channels, Snapshots.DAILY)
		saved = Snapshots.read(GUILD, snapshot_id)
		self.assertEqual((saved.reason, set(saved.channels)), ("daily", {CATEGORY, SYNCED, GENERAL, VOICE, FORUM}))
		self.assertEqual({key : saved.channels[SYNCED][key] for key in ("name", "type", "category", "position")},
		                 {"name" : "synced", "type" : 0, "category" : CATEGORY, "position" : 0})
		self.assertEqual(saved.overrides(SYNCED), {Target(MEMBER, STAFF) : Override(VIEW, SEND)})
		tag, = saved.channels[FORUM]["tags"]
		self.assertEqual((tag["name"], tag["moderated"], tag["emoji_name"]), ("Solved", True, "✅"))
		self.assertIsNone(saved.overrides(999))

	async def test_only_for_its_own_server(self) :
		snapshot_id = Snapshots.take(self.guild, self.guild.channels, Snapshots.DAILY)
		self.assertIsNone(Snapshots.read(GUILD + 1, snapshot_id))
		self.assertIsNone(Snapshots.read(GUILD, snapshot_id + 1))

	async def test_gone_after_seven_days(self) :
		old, new = self.writer(GENERAL).start(), self.writer(VOICE).start()
		with SnapshotTransactions().createsession() as session :
			age = datetime.now(timezone.utc) - timedelta(days=7, minutes=1)
			session.get(PermissionChanges, old.outcome.change_id).created_at = age
			session.get(ChannelSnapshots, self.row(old).snapshot_id).taken_at = age
			session.commit()
		purges = {purge.name : purge for purge in RetentionPolicy.registered()}
		for name in ("channel snapshots", "permission changes") :
			self.assertEqual(purges[name].days, 7)
			self.assertEqual(purges[name].run(7), 1)
		self.assertIsNone(self.row(old))
		self.assertIsNotNone(Snapshots.read(GUILD, self.row(new).snapshot_id))

	async def test_removed_with_the_server(self) :
		self.writer(GENERAL).start()
		ServerTransactions().delete_permanent(GUILD)
		self.assertEqual((self.rows(), self.rows(ChannelSnapshots)), (0, 0))


class TestOverrides(WriterTestCase) :

	async def test_merge(self) :
		merged = Override(allow=VIEW | SEND, deny=UNKNOWN).merge(deny=SEND, neutral=VIEW)
		self.assertEqual(merged, Override(deny=UNKNOWN | SEND))
		with self.assertRaises(ValueError) :
			Override().merge(allow=SEND, deny=SEND)

	async def test_from_discords_class(self) :
		self.assertEqual(Override.of(discord.PermissionOverwrite(send_messages=False, view_channel=True)),
		                 Override(VIEW, SEND))

	async def test_targets(self) :
		self.assertEqual(Target.of(self.guild.get_role(MEMBERS)), (ROLE, MEMBERS))
		self.assertEqual(Target.of(self.guild.get_member(STAFF)), (MEMBER, STAFF))
		self.assertEqual(Target.of(discord.Object(5, type=discord.Role)), (ROLE, 5))

	async def test_names(self) :
		self.assertEqual(Overrides.names_of(VIEW | SEND | UNKNOWN), ["view_channel", "send_messages", "permission_60"])

	async def test_permissions_are_worked_out_like_discord_py(self) :
		"""Against discord.py's own answer, for a member and the bot, with overrides at every level."""
		self.server.set(GENERAL, {EVERYONE : Override(deny=SEND | bits("add_reactions")),
		                          Target(ROLE, MEMBERS) : Override(allow=SEND), Target(ROLE, BOT_ROLE) : Override(deny=SEND),
		                          Target(MEMBER, STAFF) : Override(allow=bits("manage_messages"))})
		channel = self.server.channel(GENERAL)
		for member in (self.guild.me, self.guild.get_member(STAFF)) :
			held = Overrides.held_with(member, Overrides.read(channel))
			for name in ("view_channel", "send_messages", "manage_messages", "manage_roles", "manage_channels") :
				self.assertEqual(bool(held & bits(name)), getattr(channel.permissions_for(member), name), name)


class TestRoles(WriterTestCase) :

	def problem(self, role_id) :
		return Roles.role_problem(self.guild.get_role(role_id)) or ""

	async def test_a_normal_role_is_fine(self) :
		self.assertIsNone(Roles.role_problem(self.guild.get_role(MEMBERS)))

	async def test_roles_the_bot_cant_give(self) :
		self.assertIn("Everyone already has", self.problem(GUILD))
		self.assertIn("integration", self.problem(BOOSTERS))
		self.assertIn("not below", self.problem(HIGH))
		self.assertIsNotNone(Roles.cannot_give(self.guild.get_role(BOT_ROLE)), "its own highest role")

	async def test_the_bot_needs_manage_roles(self) :
		self.server = Server(BASE & ~bits("manage_roles"))
		self.guild = self.server.guild
		self.assertIn("Manage Roles", self.problem(MEMBERS))

	async def test_roles_with_dangerous_permissions(self) :
		role = self.guild.get_role(ADMINS)
		self.assertIsNone(Roles.cannot_give(role), "it can, but it shouldn't")
		self.assertIn("Administrator", self.problem(ADMINS))
		for name in Dangerous.DANGEROUS_PERMISSIONS :
			role._permissions = bits(name)
			self.assertTrue(Dangerous.is_dangerous(role), name)
			self.assertIsNotNone(Roles.should_not_give(role), name)

	async def test_roles_that_make_someone_staff_are_only_for_staff_to_give(self) :
		"""role_problem() lets a staff member give them by hand; nothing hands them out by itself."""
		role = self.guild.get_role(MEMBERS)
		self.assertIsNone(Roles.automatic_role_problem(role))
		role._permissions = bits("manage_messages")
		self.assertIsNone(Roles.role_problem(role))
		self.assertIn("staff permissions, so it can't", Roles.automatic_role_problem(role))
		role._permissions = 0
		self.server.set(GENERAL, {Target(ROLE, MEMBERS) : Override(allow=bits("manage_roles"))})
		self.assertIsNone(Roles.role_problem(role))
		self.assertIn(f"in <#{GENERAL}>, so members can't", Roles.automatic_role_problem(role, "members can't pick it"))

	async def test_names_cant_ping(self) :
		self.guild.get_role(HIGH).name = "@here"
		self.assertNotIn("@here", self.problem(HIGH))

	async def test_newly_dangerous(self) :
		before, after = discord.Permissions(ban_members=True), discord.Permissions(ban_members=True, manage_roles=True)
		self.assertEqual(Dangerous.newly_dangerous(before, after), ["manage_roles"])
		self.assertEqual(Dangerous.newly_dangerous(after, before), [])


if __name__ == "__main__" :
	unittest.main()
