"""Tests for /feed (modules/Feeds.py, classes/feeds/Feeds.py, overhaul item 10-4).

Feeds can be added, changed, removed, listed and tested; the number and interval follow the tier; and only the chosen
role is pinged. Uses the poller tests' server and fake source.
"""
import asyncio
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from tests.test_modules import test_feed_poller as base
from tests.test_modules.test_feed_poller import CHANNEL, GUILD, OTHER, ROLE, STAFF, news

from classes.feeds import Feeds, Poller, Posting  # noqa: E402
from classes.feeds.SafeFetch import FetchError  # noqa: E402
from classes.feeds.Source import LIVE, Batch, Found  # noqa: E402
from classes.gdpr import Registry  # noqa: E402
import classes.gdpr.Sources  # noqa: E402, F401
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.support.PermissionNotice import PermissionNotice  # noqa: E402
from data.enums.Feeds import FeedPause  # noqa: E402
from modules import Feeds as Commands  # noqa: E402
from modules.Feeds import FeedCommands  # noqa: E402

FAKE = SimpleNamespace(value="fake", name="Fake")


class FeedsCase(base.PollerCase) :

	def setUp(self) :
		super().setUp()
		Feeds.reset()
		StaffScopes.clear_cache()
		self.home = self.guilds[GUILD]
		self.home.owner_id = 1
		self.allowed = base.ALLOWED  # what the bot may do
		for channel in self.home.channels_by_id.values() :
			channel.permissions_for.side_effect = lambda who : self.allowed if who is self.home.me else who.guild_permissions
		self.role = self.home.get_role(ROLE)
		self.role.is_default.return_value, self.role.mentionable = False, True
		self.log = self.enterContext(patch.object(Commands, "log_change"))
		self.source.resolve = self.resolve
		self.source.pages["a"] = news("two", "one", etag="e1")

	def tearDown(self) :
		StaffScopes.clear_cache()
		super().tearDown()

	async def resolve(self, link) :
		if link not in self.source.pages :
			raise FetchError("Nothing there.")
		answer = self.source.pages[link]
		if isinstance(answer, Exception) :
			raise answer
		return Found(link, f"Feed {link}", answer)

	def member(self, **permissions) :
		member = MagicMock(spec=discord.Member, id=STAFF, guild=self.home, mention=f"<@{STAFF}>", roles=[])
		member.guild_permissions = discord.Permissions(**permissions)
		return member

	def click(self, user=None) :
		click = MagicMock(guild=self.home, guild_id=GUILD, user=user or self.member(manage_guild=True),
		                  channel=self.home.get_channel(CHANNEL))
		click.response.is_done = MagicMock(return_value=False)

		def answered(*_, **__) :
			click.response.is_done.return_value = True

		click.response.send_message = AsyncMock(side_effect=answered)
		click.response.defer = AsyncMock(side_effect=answered)
		click.followup.send = AsyncMock()
		return click

	async def use(self, command, *args, user=None, **options) -> str :
		"""Runs a command and the queue; returns every answer. They're always private."""
		click = self.click(user)
		await getattr(FeedCommands, command).callback(FeedCommands(None), click, *args, **options)
		await self.drain()
		calls = click.response.send_message.await_args_list + click.followup.send.await_args_list
		self.assertTrue(all(call.kwargs["ephemeral"] for call in calls))
		return "\n".join(call.args[0] for call in calls)

	async def add_feed(self, link="a", channel=CHANNEL, **options) -> str :
		return await self.use("add", FAKE, link, self.home.get_channel(channel), **options)

	def only(self) :
		row, = self.rows.for_server(GUILD)
		return row


class TestAdd(FeedsCase) :

	async def test_add(self) :
		answer = await self.add_feed(role=self.role, message="{title}!")
		self.assertIn("**Feed a** are posted in <#101010>. I check every 15 minutes", answer)
		self.assertNotIn("⚠️", answer)
		row = self.only()
		self.assertEqual((row.name, row.address, row.channel_id, row.role_id, row.message, row.created_by, row.etag),
		                 ("Feed a", "a", CHANNEL, ROLE, "{title}!", STAFF, "e1"))
		self.assertEqual(self.log.call_args.args[1 :], ("feed Feed a", "added, posts in <#101010>"))

	async def test_adding_posts_nothing_old(self) :
		await self.add_feed()
		row = self.only()
		self.now = row.checked_at
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), [])
		self.source.pages["a"] = news("three", "two", "one")
		await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), ["three"])

	async def test_added_while_live(self) :
		self.source.pages["a"] = news("s1", etag=LIVE)
		with patch.object(base.FakeSource, "live", True) :
			await self.add_feed()
			self.now = self.only().checked_at
			self.source.pages["a"] = news("s2", etag=LIVE)
			await self.check(timedelta(minutes=15))
		self.assertEqual(self.posted(), [])

	async def test_what_cannot_be_read_is_not_saved(self) :
		self.source.pages["bug"] = KeyError("x")
		self.assertIn("Nothing there.", await self.add_feed("b"))
		with self.assertLogs(level="ERROR") :
			self.assertIn("more than I can read", await self.add_feed("bug"))
		with patch.object(base.FakeSource, "problem", lambda s : "This bot has no key.") :
			self.assertIn("no key", await self.add_feed())
		self.assertEqual(self.rows.for_server(GUILD), [])
		self.log.assert_not_called()

	async def test_not_twice_in_one_channel(self) :
		await self.add_feed()
		self.assertIn("already posted", await self.add_feed())
		await self.add_feed(channel=CHANNEL + 1)
		self.assertEqual(self.rows.count(GUILD), 2)

	async def test_five_feeds_or_fifty_with_premium(self) :
		for n in range(4) :
			self.add(str(n))
		await self.add_feed()
		answer = await self.add_feed(channel=CHANNEL + 1)
		self.assertIn("has 5 feeds", answer)
		self.assertIn("Premium servers can have 50", answer)
		AccessControl().premium.append(GUILD)
		self.assertIn("every 5 minutes", await self.add_feed(channel=CHANNEL + 1))
		for n in range(44) :
			self.add(f"x{n}")
		self.source.pages["b"] = Batch()
		self.assertIn("has 50 feeds", await self.add_feed("b"))
		self.assertEqual(self.rows.count(GUILD), 50)

	async def test_two_at_the_same_moment_still_stay_under_the_limit(self) :
		for n in range(4) :
			self.add(str(n))
		self.source.pages["b"] = Batch()
		together = asyncio.Event()

		async def slow(link) :
			await together.wait()
			return await self.resolve(link)

		self.source.resolve = slow
		both = [asyncio.create_task(self.add_feed(link)) for link in ("a", "b")]
		await asyncio.sleep(0)
		together.set()
		await asyncio.gather(*both)
		self.assertEqual(self.rows.count(GUILD), 5)

	async def test_not_too_many_at_once(self) :
		for _ in range(Feeds.READS) :
			await self.add_feed("missing")
		self.assertIn("in a minute", await self.add_feed())

	async def test_missing_permissions(self) :
		self.allowed = discord.Permissions(view_channel=True)
		with patch.object(PermissionNotice, "respond", AsyncMock()) as respond :
			await self.add_feed()
		self.assertEqual(respond.await_args.kwargs["missing"], ["send_messages", "embed_links"])
		self.assertEqual(self.rows.for_server(GUILD), [])


class TestRole(FeedsCase) :

	async def add_as(self, member, bot) -> str :
		"""Adds a feed that pings the role; the arguments say who may mention every role."""
		self.allowed = base.ALLOWED | discord.Permissions(mention_everyone=bot)
		return await self.add_feed(role=self.role, user=self.member(manage_guild=True, mention_everyone=member))

	async def test_only_a_role_you_can_mention_yourself(self) :
		self.role.mentionable = False
		self.assertIn("can't mention <@&555>", await self.add_as(member=False, bot=True))
		self.assertIn("are posted in", await self.add_as(member=True, bot=True))
		feed = str(self.only().id)
		self.assertIn("can't mention", await self.use("edit", feed, role=self.role))
		self.assertIn("Changed", await self.use("edit", feed, message="Hi"), "someone else picked the role, and it stays")

	async def test_says_when_the_bot_cannot_ping_it(self) :
		self.role.mentionable = False
		self.assertIn("Nobody gets a ping yet", await self.add_as(member=True, bot=False))

	async def test_never_everyone(self) :
		self.role.is_default.return_value = True
		self.assertIn("can't ping @everyone", await self.add_as(member=True, bot=True))


class TestChange(FeedsCase) :

	async def test_edit(self) :
		feed = str(self.add(message="Old"))
		self.assertIn("in <#101011>, pings <@&555>", await self.use(
			"edit", feed, channel=self.home.get_channel(CHANNEL + 1), role=self.role, message="New"))
		row = self.only()
		self.assertEqual((row.channel_id, row.role_id, row.message), (CHANNEL + 1, ROLE, "New"))
		await self.use("edit", feed, clear=SimpleNamespace(value="role"))
		await self.use("edit", feed, clear=SimpleNamespace(value="message"))
		self.assertEqual((self.only().role_id, self.only().message), (None, None))
		self.assertIn("Pick something", await self.use("edit", feed))

	async def test_pause_and_go_on(self) :
		feed = str(self.add(seen=["one"], failures=3))
		self.assertIn("paused by staff", await self.use("edit", feed, paused=True))
		await self.check()
		self.assertEqual(self.asked, [])
		await self.use("edit", feed, paused=False)
		self.assertEqual((self.only().paused, self.only().failures), (None, 0))
		await self.check()
		self.assertEqual(self.posted(), ["two"])
		self.assertEqual([call.args[2] for call in self.log.call_args_list], ["paused", "goes on"])

	async def test_another_channel_solves_a_deleted_one(self) :
		feed = str(self.add(channel_id=404, paused=FeedPause.NO_CHANNEL))
		self.assertIn("can't go on yet: the channel was deleted", await self.use("edit", feed, paused=False))
		await self.use("edit", feed, message="Hi")
		self.assertEqual(self.only().paused, FeedPause.NO_CHANNEL)
		await self.use("edit", feed, channel=self.home.get_channel(CHANNEL))
		self.assertIsNone(self.only().paused)

	async def test_another_channel_does_not_restart_what_staff_paused(self) :
		feed = str(self.add(paused=FeedPause.STAFF))
		await self.use("edit", feed, channel=self.home.get_channel(CHANNEL + 1))
		self.assertEqual(self.only().paused, FeedPause.STAFF)

	async def test_remove(self) :
		feed = str(self.add())
		self.assertIn("no longer follow **Feed a**", await self.use("remove", feed))
		self.assertEqual(self.rows.for_server(GUILD), [])
		self.assertIn("no feed like that", await self.use("remove", feed))

	async def test_only_your_own_servers_feeds(self) :
		theirs = self.add(guild=OTHER)
		for chosen in (str(theirs), "0", "-1", "x", "²", "9" * 40, "") :
			for command in ("remove", "test") :
				self.assertIn("no feed like that", await self.use(command, chosen))
			self.assertIn("no feed like that", await self.use("edit", chosen, paused=True))
		self.assertIsNotNone(self.rows.get(theirs))


class TestList(FeedsCase) :

	async def test_list(self) :
		self.assertIn("no feeds", await self.use("list_feeds"))
		self.add("a", role_id=ROLE)
		self.add("b_[x](https://evil.example)", failures=2)
		self.add("c", paused=FeedPause.FAILED)
		self.add("d", source="gone")
		self.add("e", recent_items=None, checked_at=None)
		for n in range(3) :
			self.add(str(n))
		lines = (await self.use("list_feeds")).splitlines()
		self.assertEqual(lines[0], "Feeds (8 of 5), checked every 15 minutes:")
		for line, part in zip(lines[1 :], (
				"**Fake: Feed a** in <#101010>, pings <@&555> (checked <t:", r"b\_\[x\]\(evil.example\)** in <#101010> (the last 2 checks",
				"(paused: it couldn't be read)", "(I can't read this", "(not checked yet)", "(checked", "(waits:", "(waits:"), strict=True) :
			self.assertIn(part, line)

	async def test_many_feeds(self) :
		for n in range(50) :
			self.add(str(n), name="x" * 100)
		self.assertEqual((await self.use("list_feeds")).count("\n- "), 50)

	async def test_autocomplete(self) :
		self.add("a")
		self.add("b", channel_id=404)
		self.add("theirs", guild=OTHER)
		names = [choice.name for choice in await Commands._feeds(self.click(), "")]
		self.assertEqual(names, ["Feed a → #news", "Feed b → #deleted channel"])
		self.assertEqual(len(await Commands._feeds(self.click(), "FEED B")), 1)
		self.assertEqual(await Commands._feeds(self.click(self.member()), ""), [])


class TestTest(FeedsCase) :

	async def test_posts_the_newest_without_a_ping(self) :
		feed = self.add(role_id=ROLE, paused=FeedPause.FAILED)
		self.assertIn("Posted in <#101010>", await self.use("test", str(feed)))
		self.assertEqual(self.posted(), ["two"])
		sent = self.home.get_channel(CHANNEL).send.await_args.kwargs
		self.assertEqual(sent["content"], f"<@&{ROLE}>")
		self.assertEqual(sent["allowed_mentions"].to_dict(), {"parse" : []})
		self.assertEqual(self.rows.get(feed).recent_items, "[]", "the real post still comes, with its ping")

	async def test_nothing_to_post(self) :
		feed = str(self.add())
		self.source.pages["a"] = Batch()
		self.assertIn("nothing in it", await self.use("test", feed))
		with patch.object(base.FakeSource, "live", True) :
			self.assertIn("isn't live", await self.use("test", feed))
		self.source.pages["a"] = FetchError("It's gone.")
		self.assertIn("It's gone.", await self.use("test", feed))
		self.assertIn("channel was deleted", await self.use("test", str(self.add(channel_id=404))))

	async def test_discord_refuses(self) :
		self.home.get_channel(CHANNEL).send.side_effect = discord.HTTPException(MagicMock(status=400, reason=""), "Bad embed")
		self.assertIn("refused", await self.use("test", str(self.add())))


class TestWho(FeedsCase) :

	async def test_who_may(self) :
		for name in ("add", "edit", "remove", "list_feeds", "test") :
			check, = getattr(FeedCommands, name).checks
			self.assertTrue(check(self.click()))
			self.assertFalse(check(self.click(self.member(manage_messages=True, send_messages=True))))

	async def test_a_group_that_is_limited_to_a_channel(self) :
		"""They can't reach another channel by naming it, or by picking a feed that posts there."""
		StaffScopes._cache[GUILD] = (StaffScopes.Group(9, "senior", frozenset({StaffScopes.MANAGE_FEEDS}),
		                                               frozenset({CHANNEL + 1})),)
		user = self.member()
		user.roles = [SimpleNamespace(id=9)]
		for channel in self.home.channels_by_id.values() :
			channel.category_id = None
		here, there = self.add("b", channel_id=CHANNEL + 1), self.add()
		for command, options in (("remove", {}), ("test", {}), ("edit", {"paused" : True})) :
			self.assertIn("can't change feeds in <#101010>", await self.use(command, str(there), user=user, **options))
		self.assertIn("can't set up feeds in <#101010>", await self.use(
			"edit", str(here), channel=self.home.get_channel(CHANNEL), user=user))
		self.assertIn("can't set up feeds", await self.use("add", FAKE, "a", self.home.get_channel(CHANNEL), user=user))
		self.assertIn("Changed", await self.use("edit", str(here), paused=True, user=user))

	async def test_data_removal(self) :
		self.add()
		self.assertEqual(Registry.erase(STAFF), [])
		self.assertIsNone(self.only().created_by)


class TestHelp(unittest.TestCase) :

	def test_the_numbers_in_the_help_text(self) :
		text = FeedCommands.add.callback.__doc__
		for number in (f"{Poller.FREE_FEEDS} feeds", f"{Poller.PREMIUM_FEEDS}, checked", "every 15 minutes", "every 5 minutes",
		               f"{Poller.MAX_FAILURES} times") :
			self.assertIn(number, text)
		self.assertEqual((Poller.FREE_EVERY, Poller.PREMIUM_EVERY), (timedelta(minutes=15), timedelta(minutes=5)))

	def test_every_placeholder_is_documented(self) :
		page = (Path(__file__).parents[2] / "docs" / "placeholders.md").read_text(encoding="utf-8")
		for name, text in Posting.PLACEHOLDERS.items() :
			self.assertIn(f"| `{{{name}}}` | {text} |", page)


if __name__ == "__main__" :
	unittest.main()
