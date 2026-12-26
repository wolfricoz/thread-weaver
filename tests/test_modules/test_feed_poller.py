"""Tests for the feed store and poller (classes/feeds/Poller.py, Posting.py, overhaul item 10-1).

Due feeds are checked on time, new items are posted once (also around a restart), adding a feed posts nothing old,
and a feed that can't be read or posted pauses, with one message to staff. The source is a fake; nothing is fetched.
"""
import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.feeds import Poller, Posting  # noqa: E402
from classes.feeds.SafeFetch import FetchError  # noqa: E402
from classes.feeds.Source import LIVE, Batch, Source, SourceDown, Wanted, item  # noqa: E402
from classes.feeds.sources import SOURCES  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging.LogRouter import LogCategory, LogRouter  # noqa: E402
from data.enums.Feeds import FeedPause  # noqa: E402
from database.transactions.FeedTransactions import FeedTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from tasks.FeedTask import FeedTask  # noqa: E402

GUILD, OTHER, CHANNEL, ROLE, STAFF = 10101, 10102, 101010, 555, 7
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
ALLOWED = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)


class FakeSource(Source) :
	"""Answers from a table; an exception in it is raised."""
	name, label = "fake", "Fake"

	def __init__(self) :
		self.pages, self.asked, self.waiting = {}, [], {}
		self.running = self.most = 0

	async def read(self, wanted) :
		self.asked.append(wanted)
		self.running += 1
		self.most = max(self.most, self.running)
		try :
			await asyncio.sleep(0)
			for one in wanted :
				if one.address in self.waiting :
					await self.waiting[one.address].wait()
			found = {one.address : self.pages.get(one.address, Batch()) for one in wanted}
			for answer in found.values() :
				if isinstance(answer, Exception) :
					raise answer
			return found
		finally :
			self.running -= 1


def news(*names, times=None, **options) -> Batch :
	"""Items by name, newest first."""
	return Batch(tuple(item(n, n, f"https://example.com/{n}", time=(times or {}).get(n)) for n in names), **options)


class PollerCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		self.rows, self.source = FeedTransactions(), FakeSource()
		self.now = NOW
		for p in (patch.dict(SOURCES, {"fake" : self.source}), patch.object(AccessControl(), "premium", []),
		          patch.dict(ConfigData().data, {str(g) : {"MODULE_FEEDS" : "ENABLED"} for g in (GUILD, OTHER)}),
		          patch.object(LogRouter, "post", side_effect=lambda *a, **k : self.logged.append(a[1 :]) or self.has_log)) :
			self.enterContext(p)
		self.logged, self.has_log = [], True
		self.guilds = {g : self.guild(g) for g in (GUILD, OTHER)}
		self.bot = SimpleNamespace(get_guild=self.guilds.get, wait_until_ready=AsyncMock())
		Queue().clear()
		Poller.reset()

	def tearDown(self) :
		Queue().clear()
		Poller.reset()
		drop_bot_database()

	def guild(self, guild_id) :
		ServerTransactions().add(guild_id, "owner", "Books", 5, "", True)
		guild = MagicMock(id=guild_id, unavailable=False, member_count=5)
		guild.name = "Books"
		guild.owner.send = AsyncMock()
		guild.channels_by_id = {c : self.channel(guild, c) for c in (CHANNEL, CHANNEL + 1)}
		guild.get_channel = guild.channels_by_id.get
		role = MagicMock(spec=discord.Role, id=ROLE, mention=f"<@&{ROLE}>")
		guild.get_role = {ROLE : role}.get
		guild.people = {STAFF : MagicMock(send=AsyncMock())}
		guild.get_member = guild.people.get
		return guild

	@staticmethod
	def channel(guild, channel_id) :
		channel = MagicMock(spec=discord.TextChannel, id=channel_id, guild=guild, mention=f"<#{channel_id}>")
		channel.name = "news"
		channel.permissions_for.return_value = ALLOWED
		channel.send = AsyncMock()
		return channel

	def add(self, address="a", seen=(), guild=GUILD, **values) -> int :
		"""A feed that was last checked an hour ago, or never."""
		start = {"recent_items" : json.dumps([item(n, n).id for n in seen]), "checked_at" : NOW - timedelta(hours=1)}
		return self.rows.add(**{"server_id" : guild, "channel_id" : CHANNEL, "source" : "fake", "name" : f"Feed {address}",
		                        "address" : address, "created_by" : STAFF, **start, **values})

	async def drain(self) :
		while not Queue().empty() :
			await Queue().start()

	async def check(self, later: timedelta = timedelta(), post=True) :
		"""One round of the task, `later` than the last one, with the queue after it."""
		self.now += later
		await asyncio.gather(*Poller.start_due(self.bot, self.now))
		await asyncio.sleep(0)
		if post :
			await self.drain()

	def posted(self, guild=GUILD, channel=CHANNEL) -> list[str] :
		"""The names of the posted items, in order."""
		return [c.kwargs["embed"].url.split("/")[-1] for c in
		        self.guilds[guild].channels_by_id[channel].send.await_args_list]

	@property
	def asked(self) -> list[str] :
		return [one.address for wanted in self.source.asked for one in wanted]


class TestNewItems(PollerCase) :

	async def test_the_first_check_posts_nothing(self) :
		self.source.pages["a"] = news("two", "one")
		self.add(recent_items=None, checked_at=None)
		await self.check()
		self.assertEqual(self.posted(), [])
		self.source.pages["a"] = news("three", "two", "one")
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["three"])

	async def test_a_feed_that_started_empty(self) :
		self.add(recent_items=None, checked_at=None)
		await self.check()
		self.source.pages["a"] = news("one")
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["one"])

	async def test_new_items_once_and_oldest_first(self) :
		self.add(seen=["one"])
		self.source.pages["a"] = news("three", "two", "one")
		await self.check()
		self.assertEqual(self.posted(), ["two", "three"])
		for _ in range(3) :
			await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["two", "three"])

	async def test_goes_through_the_low_lane(self) :
		self.add(seen=["one"])
		self.source.pages["a"] = news("two", "one")
		await self.check(post=False)
		self.assertEqual((len(Queue().low_priority_queue), len(Queue().get_queue_items())), (1, 1))
		await self.drain()

	async def test_a_restart_before_posting_loses_nothing(self) :
		feed = self.add(seen=["one"], etag="old")
		self.source.pages["a"] = news("two", "one", etag="new")
		await self.check(post=False)
		self.assertEqual(self.rows.get(feed).etag, "old", "or the next check would hear that nothing changed")
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()  # the bot stopped
		Poller.reset()
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["two"])
		await self.check(timedelta(minutes=15))
		self.assertEqual((self.posted(), self.rows.get(feed).etag), (["two"], "new"))

	async def test_a_restart_after_posting_posts_nothing_twice(self) :
		self.add(seen=["one"])
		self.source.pages["a"] = news("two", "one")
		await self.check()
		Poller.reset()
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["two"])

	async def test_a_full_queue_does_not_post_twice(self) :
		self.add(seen=["one"])
		self.source.pages["a"] = news("two", "one")
		for _ in range(3) :
			await self.check(timedelta(minutes=15), post=False)
		self.assertEqual(len(Queue().low_priority_queue), 3)
		await self.drain()
		self.assertEqual(self.posted(), ["two"])

	async def test_it_is_marked_before_it_is_sent(self) :
		"""A crash while sending may lose an item, but never repeats it."""
		feed = self.add(seen=["one"])
		self.source.pages["a"] = news("two", "one")
		seen = []
		self.guilds[GUILD].channels_by_id[CHANNEL].send.side_effect = lambda **_ : seen.append(
			item("two", "").id in self.rows.get(feed).recent_items)
		await self.check()
		self.assertEqual(seen, [True])

	async def test_at_most_five_at_once(self) :
		self.add(seen=["old"])
		self.source.pages["a"] = news(*(f"n{n}" for n in range(9, 0, -1)), "old")
		await self.check()
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["n5", "n6", "n7", "n8", "n9"])

	async def test_a_deleted_item_does_not_bring_back_an_old_one(self) :
		names = [f"n{n}" for n in range(30, 0, -1)]
		self.add(recent_items=None, checked_at=None)
		self.source.pages["a"] = news(*names)
		await self.check()
		names.remove("n25")  # n10 moves up into the 20 that are looked at
		self.source.pages["a"] = news(*names)
		await self.check(timedelta(minutes=15))
		self.source.pages["a"] = news("n31", *names)
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["n31"])

	async def test_an_older_copy_of_the_feed(self) :
		"""Some websites answer from several servers that don't update at the same time."""
		names = [f"n{n}" for n in range(30, 0, -1)]
		self.add(seen=names[:20])
		for page in (["n31", *names], names, ["n31", *names], names, ["n31", *names]) :
			self.source.pages["a"] = news(*page)
			await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["n31"])

	async def test_new_ids_for_old_items(self) :
		old = {f"x{n}" : NOW - timedelta(days=30 + n) for n in range(5)}
		self.add(seen=["a1", "a2"])
		self.source.pages["a"] = news("fresh", *old, times={**old, "fresh" : NOW})
		await self.check()
		self.assertEqual(self.posted(), ["fresh"])

	async def test_no_flood_after_a_long_time_away(self) :
		self.add(seen=["one"], checked_at=NOW - timedelta(days=3))
		self.source.pages["a"] = news("three", "two", "one")
		await self.check()
		self.assertEqual(self.posted(), [])

	async def test_live(self) :
		"""Posted when it goes from off to on: not on every check, and not when a running stream gets a new id."""
		feed = self.add()
		with patch.object(FakeSource, "live", True) :
			for page, posts in ((Batch(), 0), (news("s1", etag=LIVE), 1), (news("s1", etag=LIVE), 1),
			                    (news("s2", etag=LIVE), 1), (Batch(), 1), (news("s2", etag=LIVE), 1), (Batch(), 1),
			                    (news("s3", etag=LIVE), 2)) :
				self.source.pages["a"] = page
				await self.check(timedelta(minutes=15))
				self.assertEqual(len(self.posted()), posts)
		self.assertEqual(self.rows.get(feed).failures, 0)


class TestDue(PollerCase) :

	async def test_every_15_minutes_or_5_with_premium(self) :
		self.add("free")
		self.add("premium", guild=OTHER)
		AccessControl().premium.append(OTHER)
		await self.check()
		self.source.asked.clear()
		for _ in range(30) :
			await self.check(timedelta(minutes=1))
		self.assertEqual((self.asked.count("free"), self.asked.count("premium")), (2, 6))

	async def test_a_late_round_is_made_up(self) :
		self.add()
		await self.check()
		await self.check(timedelta(minutes=14, seconds=59.9))
		self.assertEqual(len(self.asked), 2)

	async def test_feeds_over_the_limit_wait(self) :
		for n in range(7) :
			self.add(str(n))
		self.add("other", guild=OTHER)
		await self.check()
		self.assertEqual(sorted(self.asked), ["0", "1", "2", "3", "4", "other"])
		self.assertTrue(all(row.paused is None for row in self.rows.for_server(GUILD)), "they go on when premium returns")
		AccessControl().premium.append(GUILD)
		self.source.asked.clear()
		await self.check(timedelta(minutes=5))
		self.assertEqual(sorted(self.asked), [str(n) for n in range(7)])

	async def test_a_paused_feed_makes_room(self) :
		first = self.add("0")
		for n in range(1, 6) :
			self.add(str(n))
		self.rows.pause(FeedPause.STAFF, feed_id=first)
		await self.check()
		self.assertEqual(sorted(self.asked), ["1", "2", "3", "4", "5"])

	async def test_who_is_skipped(self) :
		self.add("off")
		self.add("left", guild=OTHER)
		ConfigData().data[str(GUILD)] = {}
		del self.guilds[OTHER]
		await self.check()
		self.assertEqual(self.asked, [])

	async def test_a_source_that_cannot_be_used(self) :
		feed = self.add()
		with patch.object(FakeSource, "problem", lambda s : "no key") :
			await self.check()
		self.assertEqual((self.asked, self.rows.get(feed).failures), ([], 0))
		self.add(source="gone")
		await self.check()
		self.assertEqual(len(self.asked), 1)


class TestReading(PollerCase) :

	async def test_the_same_address_is_read_once(self) :
		self.add(seen=["one"], etag="e1", last_modified="monday")
		self.add(seen=["one"], etag="e1", last_modified="monday", guild=OTHER)
		self.source.pages["a"] = news("two", "one")
		await self.check()
		self.assertEqual(self.source.asked, [[Wanted("a", "e1", "monday")]])
		self.assertEqual((self.posted(), self.posted(OTHER)), (["two"], ["two"]))

	async def test_an_etag_only_counts_if_everyone_has_it(self) :
		self.add(etag="e1")
		self.add(etag="e2", guild=OTHER)
		self.add(etag="e2", guild=OTHER, channel_id=CHANNEL + 1)
		await self.check()
		self.assertEqual(self.source.asked, [[Wanted("a")]])

	async def test_nothing_changed(self) :
		feed = self.add(seen=["one"], etag="e1", failures=4)
		self.source.pages["a"] = None
		await self.check()
		row = self.rows.get(feed)
		self.assertEqual((row.etag, row.failures, row.checked_at), ("e1", 0, NOW))
		self.assertEqual(self.posted(), [])

	async def test_many_addresses_in_one_call(self) :
		AccessControl().premium.append(GUILD)
		for n in range(25) :
			self.add(str(n))
		with patch.object(FakeSource, "together", 10) :
			await self.check()
		self.assertEqual([len(wanted) for wanted in self.source.asked], [10, 10, 5])

	async def test_a_slow_website_holds_up_nobody(self) :
		self.source.waiting["slow"] = asyncio.Event()
		with patch.object(FakeSource, "host", lambda s, address : address) :
			self.add("slow", seen=["one"])
			self.add("quick", seen=["one"], channel_id=CHANNEL + 1)
			self.source.pages.update(slow=news("two", "one"), quick=news("two", "one"))
			checks = Poller.start_due(self.bot, self.now)
			await asyncio.wait(checks, return_when=asyncio.FIRST_COMPLETED)
			await self.drain()
			self.assertEqual((self.posted(channel=CHANNEL + 1), self.posted()), (["two"], []))
			# The next round leaves the slow one alone, and does the rest.
			Poller.start_due(self.bot, self.now + timedelta(minutes=15))
			await asyncio.sleep(0.01)
			self.assertEqual((self.asked.count("slow"), self.asked.count("quick")), (1, 2))
			self.source.waiting["slow"].set()
			await asyncio.gather(*checks)
			await self.drain()
		self.assertEqual(self.posted(), ["two"])
		self.assertEqual(Poller._busy, set())

	async def test_few_at_once_per_website(self) :
		AccessControl().premium.append(GUILD)
		for n in range(30) :
			self.add(str(n))
		await self.check()
		self.assertEqual(self.source.most, Poller.PER_WEBSITE)
		with patch.object(FakeSource, "host", lambda s, address : address) :
			await self.check(timedelta(minutes=5))
		self.assertEqual(self.source.most, Poller.CHECKS)


class TestPausing(PollerCase) :

	async def test_ten_failures_in_a_row(self) :
		feed = self.add()
		self.source.pages["a"] = FetchError("It's gone.")
		for _ in range(9) :
			await self.check(timedelta(minutes=15))
		self.assertEqual((self.rows.get(feed).paused, self.logged), (None, []))
		for _ in range(3) :
			await self.check(timedelta(minutes=15))
		self.assertEqual((self.rows.get(feed).paused, len(self.asked)), (FeedPause.FAILED, 10))
		(category, entry), = self.logged
		self.assertEqual(category, LogCategory.BOT_SETTINGS)
		self.assertIn("Feed a", entry.text)
		self.assertIn("It's gone.", entry.text)

	async def test_a_good_check_starts_the_count_over(self) :
		feed = self.add()
		for n in range(20) :
			self.source.pages["a"] = Batch() if n == 9 else FetchError("No.")
			await self.check(timedelta(minutes=15))
		self.assertEqual(self.rows.get(feed).paused, FeedPause.FAILED)
		self.assertEqual(len(self.asked), 20)

	async def test_a_service_that_is_down_does_not_count(self) :
		feed = self.add()
		self.source.pages["a"] = SourceDown("Down.")
		for _ in range(12) :
			await self.check(timedelta(minutes=15))
		self.assertEqual((self.rows.get(feed).failures, len(self.asked)), (0, 12))

	async def test_a_bug_counts_as_a_failure_and_stays_with_its_feed(self) :
		bad, good = self.add("bad"), self.add("good", seen=["one"])
		self.source.pages.update(bad=KeyError("x"), good=news("two", "one"))
		with self.assertLogs(level="ERROR") :
			await self.check()
		self.assertEqual((self.rows.get(bad).failures, self.rows.get(good).failures), (1, 0))
		self.assertEqual(self.posted(), ["two"])

	async def test_a_deleted_channel(self) :
		feeds = [self.add("a"), self.add("b"), self.add("c", channel_id=CHANNEL + 1)]
		del self.guilds[GUILD].channels_by_id[CHANNEL]
		await self.check()
		await self.check(timedelta(minutes=15))
		self.assertEqual([self.rows.get(f).paused for f in feeds], [FeedPause.NO_CHANNEL, FeedPause.NO_CHANNEL, None])
		self.assertEqual(len(self.logged), 1, "one message for both feeds")
		self.assertIn("2 feeds", self.logged[0][1].text)

	async def test_a_missing_permission(self) :
		feed = self.add()
		self.guilds[GUILD].channels_by_id[CHANNEL].permissions_for.return_value = discord.Permissions(view_channel=True)
		for _ in range(2) :
			await self.check(timedelta(minutes=15))
		self.assertEqual((self.rows.get(feed).paused, self.asked), (FeedPause.NO_PERMISSION, []))
		self.assertEqual(len(self.logged), 1)
		self.assertIn("**Send Messages**, **Embed Links**", self.logged[0][1].text)

	async def test_closed_between_the_check_and_the_post(self) :
		feed = self.add(seen=["one"])
		self.source.pages["a"] = news("three", "two", "one")
		await self.check(post=False)
		self.guilds[GUILD].channels_by_id[CHANNEL].permissions_for.return_value = discord.Permissions.none()
		await self.drain()
		self.assertEqual((self.posted(), self.rows.get(feed).paused), ([], FeedPause.NO_PERMISSION))

	async def test_discord_refuses(self) :
		for error, reason in ((discord.Forbidden, FeedPause.NO_PERMISSION), (discord.NotFound, FeedPause.NO_PERMISSION)) :
			self.logged.clear()
			feed = self.add(seen=["one"])
			self.source.pages["a"] = news("three", "two", "one")
			send = self.guilds[GUILD].channels_by_id[CHANNEL].send = AsyncMock(
				side_effect=error(MagicMock(status=403, reason=""), ""))
			await self.check()
			self.assertEqual((send.await_count, self.rows.get(feed).paused, len(self.logged)), (1, reason, 1))
			self.rows.remove(feed)

	async def test_one_refused_item_does_not_stop_the_next(self) :
		feed = self.add(seen=["one"])
		self.source.pages["a"] = news("three", "two", "one")
		send = self.guilds[GUILD].channels_by_id[CHANNEL].send
		send.side_effect = [discord.HTTPException(MagicMock(status=400, reason=""), ""), None]
		await self.check()
		self.assertEqual((send.await_count, self.rows.get(feed).paused), (2, None))

	async def test_paused_or_removed_while_it_waits(self) :
		paused, removed = self.add("a", seen=["one"]), self.add("b", seen=["one"])
		self.source.pages.update(a=news("two", "one"), b=news("two", "one"))
		await self.check(post=False)
		self.rows.pause(FeedPause.STAFF, feed_id=paused)
		self.rows.remove(removed)
		await self.drain()
		self.assertEqual((self.posted(), self.logged), ([], []))

	async def test_without_a_log_whoever_added_it_gets_a_dm(self) :
		self.has_log = False
		self.add()
		guild = self.guilds[GUILD]
		del guild.channels_by_id[CHANNEL]
		await self.check()
		self.assertIn("Feed a", guild.people[STAFF].send.await_args.args[0])
		guild.owner.send.assert_not_awaited()

	async def test_or_else_the_owner(self) :
		self.has_log = False
		guild = self.guilds[GUILD]
		del guild.channels_by_id[CHANNEL]
		self.add(created_by=None)
		await self.check()
		guild.owner.send.assert_awaited_once()
		self.add("b", created_by=STAFF)
		guild.people[STAFF].send.side_effect = discord.Forbidden(MagicMock(status=403, reason=""), "")
		await self.check()
		self.assertEqual(guild.owner.send.await_count, 2)


class TestPost(PollerCase) :

	def build(self, message=None, role=ROLE, **values) :
		row = SimpleNamespace(role_id=role, message=message, source="fake", name="My feed")
		made = item("k", values.pop("title", "Hello"), values.pop("link", "https://example.com/a"), **values)
		return Posting.build(self.guilds[GUILD], row, made)

	async def test_the_card(self) :
		post = self.build(author="Someone", time=NOW, image="https://example.com/i.png")
		embed = post["embed"]
		self.assertEqual((embed.title, embed.url, embed.description), ("Hello", "https://example.com/a", None))
		self.assertIsNone(self.build(link=None)["embed"].url)
		self.assertEqual((embed.author.name, embed.image.url, embed.timestamp, embed.footer.text),
		                 ("Someone", "https://example.com/i.png", NOW, "Fake · My feed"))
		self.assertEqual(post["content"], f"<@&{ROLE}>")
		self.assertIsNone(self.build(role=None)["content"])

	async def test_only_the_chosen_role_is_pinged(self) :
		for role, roles in ((ROLE, [self.guilds[GUILD].get_role(ROLE)]), (None, False), (404, False)) :
			post = self.build("@everyone <@1> {title}", role=role, title="@everyone <@&9> <@1>")
			allowed = post["allowed_mentions"]
			self.assertEqual((allowed.everyone, allowed.users, allowed.roles, allowed.replied_user),
			                 (False, False, roles, False))

	async def test_the_message(self) :
		post = self.build("New: {title} by {author} in {server}, {what}", author="A_b", title="*Wow*")
		self.assertEqual(post["content"], rf"<@&{ROLE}> New: \*Wow\* by A\_b in Books, {{what}}")
		self.assertIn("embed", post)
		post = self.build("{link}")
		self.assertEqual(post["content"], f"<@&{ROLE}> https://example.com/a")
		self.assertNotIn("embed", post, "Discord shows its own preview")
		self.assertIn("embed", self.build("{link}", link=None))
		self.assertLessEqual(len(self.build("{title}" * 140, title="*" * 300)["content"]), 2000)

	async def test_nothing_in_a_title_works_as_formatting(self) :
		for title in ("[free](https://evil.example)", "<@&555>", "<#1>", "</ban:1>", "<t:1:R>", "<:e:1>", "||x||", "`x`",
		              "# x", "> x", "- x", "**x**", "__x__", "~~x~~", "a\\", "https://evil.example/a)b", "HTTPS://evil.example",
		              "hthttps://tps://evil.example") :
			label = self.build(title=title)["embed"].title
			with self.subTest(title) :
				self.assertNotRegex(label, r"(?<!\\)(?:\\\\)*[*_~`|<>\[\]()#:]")
				self.assertFalse(label.endswith("\\") and not label.endswith("\\\\"))
				self.assertNotIn("https://", label.lower())

	async def test_a_title_fits_with_its_backslashes(self) :
		self.assertEqual(self.build(title="x" * 250)["embed"].title, "x" * 250)
		title = self.build(title="*" * 250)["embed"].title
		self.assertEqual((title[-3 :], len(title) <= 256), (r"\*…", True))

	async def test_what_an_item_can_hold(self) :
		made = item("k", "<b>Big</b>\n\n&amp; \u202ered\x00" + "x" * 500, "https://example.com/a b)c(d", "A\nB", None, "data:image/x")
		self.assertTrue(made.title.startswith("Big & redx"))
		self.assertEqual((len(made.title), made.author, made.link, made.image),
		                 (250, "A B", "https://example.com/a%20b%29c%28d", None))
		for link in ("javascript:alert(1)", "file:///etc/passwd", "/relative", "https://a:b@example.com", "", None, "http://",
		             "https://example.com/" + "a" * 1000, 5) :
			self.assertIsNone(item("k", "t", link).link, link)
		self.assertEqual(item("k", "<p></p>").title, "New post")
		self.assertNotEqual(item("k", "t").id, item("j", "t").id)
		self.assertEqual(len(item("k" * 5000, "t").id), 16)


class TestTask(PollerCase) :

	async def test_an_error_does_not_stop_the_task(self) :
		with patch.object(FeedTask.check_feeds, "start") :
			task = FeedTask(self.bot)
		with patch.object(Poller, "start_due", side_effect=RuntimeError) as start, self.assertLogs(level="ERROR") :
			await task.check_feeds.coro(task)
		start.assert_called_once_with(self.bot)


if __name__ == "__main__" :
	unittest.main()
