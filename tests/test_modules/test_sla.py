"""Tests for reply-time alerts (classes/discordcontrollers/forum/Sla.py, /forum sla, overhaul item 02-9).

One alert per late post, a correct daily digest, and premium only. Runs against the test database; Discord is
stubbed and the queue is drained by hand.
"""
import asyncio
import importlib.util
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import sqlalchemy as sa

from database.database import create_bot_database, drop_bot_database, engine

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import Sla  # noqa: E402
from classes.kernel import Modules, Scheduler  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from listeners.ForumThreads import ForumThreads  # noqa: E402

GUILD, FORUM, CHANNEL, OWNER, STAFF, OTHER = 1301, 13010, 13011, 1, 2, 3
NOW = datetime.now(timezone.utc)


def run(coro) :
	return asyncio.run(coro)


def drain() :
	async def go() :
		while not Queue().empty() :
			await Queue().start()

	run(go())


def post_id(hours_ago, extra=0) :
	"""A thread id that says the post was made this long ago."""
	return discord.utils.time_snowflake(NOW - timedelta(hours=hours_ago)) + extra


class SlaTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		ForumTransactions().set_settings(FORUM, sla_hours=24, sla_since=NOW - timedelta(days=30))
		self.posts = ForumThreadTransactions()
		config = {Modules.get(Modules.FORUMS).key : "ENABLED", "FORUM_SLA_CHANNEL" : str(CHANNEL)}
		self.patches = [patch.dict(ConfigData().data, {str(GUILD) : config}),
		                patch.object(AccessControl(), "premium", [GUILD])]
		for p in self.patches :
			p.start()
		Queue().clear()
		self.channel = SimpleNamespace(id=CHANNEL, send=AsyncMock(), mention=f"<#{CHANNEL}>")
		self.forum = MagicMock(spec=discord.ForumChannel, id=FORUM, mention="#help", threads=[])
		self.members = {i : self.member(i) for i in (OWNER, STAFF, OTHER)}
		self.guild = SimpleNamespace(id=GUILD, me=None, get_member=self.members.get,
		                             get_channel={CHANNEL : self.channel, FORUM : self.forum}.get,
		                             get_thread=lambda i : next((t for t in self.forum.threads if t.id == i), None))
		self.forum.guild = self.guild
		for member in self.members.values() :  # the staff check reads the member's server
			member.guild = self.guild
		self.bot = SimpleNamespace(get_channel=self.guild.get_thread, get_guild=lambda i : self.guild)

	def tearDown(self) :
		Queue().clear()
		for p in self.patches :
			p.stop()
		drop_bot_database()

	def member(self, user_id) :
		member = MagicMock(spec=discord.Member, id=user_id, bot=False, roles=[],
		                   guild_permissions=discord.Permissions(manage_messages=user_id == STAFF))
		return member

	def post(self, hours_ago, owner=OWNER, name="A post", extra=0, tracked=True) :
		thread = MagicMock(spec=discord.Thread, id=post_id(hours_ago, extra), parent_id=FORUM, archived=False,
		                   owner_id=owner, applied_tags=[], created_at=NOW - timedelta(hours=hours_ago))
		thread.name, thread.guild, thread.parent, thread.messages = name, self.guild, self.forum, []

		async def history(limit=None, oldest_first=False) :
			for message in thread.messages :
				yield message

		thread.history = history
		self.forum.threads.append(thread)
		if tracked :
			self.posts.add(thread.id, GUILD, FORUM, owner)
		return thread

	def message(self, thread, author) :
		return SimpleNamespace(id=5, channel=thread, author=self.members[author], created_at=NOW, is_system=lambda : False)

	def hourly(self) :
		Sla.check_forum(self.bot, self.forum, ForumTransactions().get(FORUM))
		drain()

	def sent(self) :
		return [c.args[0] for c in self.channel.send.call_args_list if c.args and c.args[0]]


class TestAlert(SlaTestCase) :

	def test_one_alert_per_late_post(self) :
		late = self.post(25, name="@everyone **help**")
		self.post(23)
		self.hourly()
		self.hourly()
		[text] = self.sent()
		self.assertIn(f"<#{late.id}>", text)
		self.assertIn("more than 24 hours", text)
		self.assertNotIn("@everyone", text, "a post title can't ping through the bot")

	def test_staff_reply_stops_it(self) :
		thread = self.post(25)
		listener = ForumThreads(self.bot)
		for author in (OTHER, OWNER) :
			run(listener.on_message(self.message(thread, author)))
			self.assertIsNone(self.posts.get(thread.id).first_staff_reply_at)
		run(listener.on_message(self.message(thread, STAFF)))
		self.assertEqual(self.posts.get(thread.id).first_staff_reply_at, NOW)
		self.hourly()
		self.assertEqual(self.sent(), [])

	def test_reply_missed_while_the_bot_was_down(self) :
		thread = self.post(25)
		thread.messages = [self.message(thread, OWNER), self.message(thread, STAFF)]
		self.hourly()
		self.assertEqual(self.sent(), [])
		self.assertIsNotNone(self.posts.get(thread.id).first_staff_reply_at)

	def test_left_alone(self) :
		self.post(25, owner=STAFF)
		solved, closed = self.post(25, extra=1), self.post(25, extra=2)
		self.posts.update(solved.id, solved_at=NOW)
		self.posts.update(closed.id, closed_at=NOW)
		self.post(24 * 40)  # from before it was turned on
		self.post(24 * 40, extra=1, tracked=False)
		self.hourly()
		self.assertEqual(self.sent(), [])

	def test_post_made_while_the_bot_was_down(self) :
		self.post(25, tracked=False)
		self.hourly()
		self.assertEqual(len(self.sent()), 1)

	def test_premium_only_and_off(self) :
		self.post(25)
		with patch.object(AccessControl(), "premium", []) :
			self.hourly()
		ForumTransactions().set_settings(FORUM, sla_hours=None)
		self.hourly()
		self.assertEqual(self.sent(), [])
		self.assertEqual(Scheduler.pending(GUILD), [])

	def test_deleted_alert_channel_keeps_the_alert_for_later(self) :
		thread = self.post(25)
		self.guild.get_channel = lambda i : None
		self.hourly()
		self.assertFalse(self.posts.get(thread.id).sla_alerted)


class TestDigest(SlaTestCase) :

	def digest(self) :
		run(Sla.digest(self.bot, Scheduler.Action(1, GUILD, Sla.DIGEST_KIND, None, NOW)))
		return self.channel.send.call_args.kwargs["embed"] if self.channel.send.await_count else None

	def test_scheduled_once_a_day(self) :
		self.hourly()
		self.hourly()
		[action] = Scheduler.pending(GUILD, Sla.DIGEST_KIND)
		self.assertEqual(action.run_at.astimezone(timezone.utc).hour, Sla.DIGEST_HOUR)
		morning, noon = datetime(2026, 1, 1, 7, 30, tzinfo=timezone.utc), datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
		self.assertEqual(Sla.next_digest(morning).day, 1)
		self.assertEqual(Sla.next_digest(noon).day, 2)

	def test_lists_every_open_late_post(self) :
		newer, older = self.post(30, name="Newer"), self.post(50, name="Older")
		self.posts.update(older.id, sla_alerted=True)
		self.post(2, name="Fresh")
		archived = self.post(60, name="Archived")
		archived.archived = True
		answered = self.post(70, name="Answered")
		self.posts.update(answered.id, first_staff_reply_at=NOW)
		self.post(80, owner=STAFF, name="Staff")
		embed = self.digest()
		self.assertEqual(embed.title, "2 posts waiting for a staff reply")
		self.assertLess(embed.description.index("Older"), embed.description.index("Newer"), "longest wait first")
		self.assertEqual(embed.description.count("\n"), 1)

	def test_long_list_is_cut(self) :
		for i in range(Sla.DIGEST_LINES + 3) :
			self.post(30, extra=i, name="x" * 100)
		embed = self.digest()
		self.assertIn("and 3 more", embed.description)
		self.assertLessEqual(len(embed.description), 4096)

	def test_quiet_when_nothing_waits_or_not_premium(self) :
		self.assertIsNone(self.digest())
		self.post(30)
		with patch.object(AccessControl(), "premium", []) :
			self.assertIsNone(self.digest())


class TestSetup(SlaTestCase) :

	def call(self, *args, **kwargs) :
		from modules.Forums import Forums
		inter = MagicMock(guild=self.guild)
		inter.response.send_message = AsyncMock()
		run(Forums.sla.callback(Forums(MagicMock()), inter, self.forum, *args, **kwargs))
		return inter.response.send_message.call_args.args[0]

	def test_command(self) :
		self.assertIn("off", self.call(False))
		self.assertIsNone(ForumTransactions().get(FORUM).sla_hours)
		self.assertIn("after 24 hours", self.call(True))
		since = ForumTransactions().get(FORUM).sla_since
		self.assertGreater(since, NOW - timedelta(minutes=5), "older posts don't count")
		self.assertIn("after 6 hours", self.call(True, hours=6))
		self.assertEqual(ForumTransactions().get(FORUM).sla_since, since)

	def test_needs_a_channel(self) :
		del ConfigData().data[str(GUILD)]["FORUM_SLA_CHANNEL"]
		self.assertIn("Pick a `channel`", self.call(True))
		self.assertIn(f"<#{CHANNEL}>", self.call(True, channel=self.channel))

	def test_command_is_premium(self) :
		from modules.Forums import Forums
		self.assertEqual(len(Forums.sla.checks), 2)
		inter = MagicMock(guild=self.guild)
		inter.response.send_message = AsyncMock()
		with patch.object(AccessControl(), "premium", []) :
			results = [run(check(inter)) if asyncio.iscoroutinefunction(check) else None for check in Forums.sla.checks]
		self.assertIn(False, results)

	def test_migration(self) :
		from alembic.migration import MigrationContext
		from alembic.operations import Operations
		root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
		spec = importlib.util.spec_from_file_location(
			"forum_sla", os.path.join(root, "alembic", "versions", "c8e2b40d61fa_forum_sla_columns.py"))
		migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(migration)
		columns = lambda conn : {c["name"] for c in sa.inspect(conn).get_columns("forums")}
		with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)) :
			before = columns(conn)
			migration.upgrade()
			migration.downgrade()
			self.assertEqual(before - columns(conn), {"sla_hours", "sla_since"})
			migration.upgrade()
			self.assertEqual(columns(conn), before)


if __name__ == "__main__" :
	unittest.main()
