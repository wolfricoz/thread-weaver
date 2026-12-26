"""Tests for log routing (classes/logging/LogRouter.py, /logging, overhaul item 04-1).

Each category reaches its channel or the default, ignored things are skipped, a burst becomes a few messages, and
a log channel that is gone or closed neither breaks the caller nor is asked again and again. Settings come from
the test database; Discord is stubbed and the queue is drained by hand.
"""
import asyncio
import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice

from database.database import create_bot_database, drop_bot_database

# Importing the cogs runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.kernel import Modules  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging import LogRouter as router_module  # noqa: E402
from classes.logging.LogRouter import CHANNEL_KEYS, COLOURS, LogCategory, LogRouter, MAX_EMBEDS_TEXT, MAX_PENDING, MAX_TEXT, \
	split_text  # noqa: E402
from classes.logging.entries import LogEntry  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules.Logging import LOG_KEYS, MAX_IGNORED, ServerLogs  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402

STAMP = re.compile(r"^<t:(\d+):d> <t:\1:T> ", re.M)
GUILD, DEFAULT, OWN, OTHER = 1401, 14010, 14011, 14012


def http_error(kind, status) :
	return kind(SimpleNamespace(status=status, reason=""), "refused")


def empty_queue() :
	for task in Queue().get_queue_items() :
		task.close()
	Queue().clear()


class LogTestCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(GUILD, "owner", "Server", 1, "", True)
		ConfigData().load_guild(GUILD)
		self.notify = AsyncMock()
		self.patches = [patch.object(router_module, "COMBINE_SECONDS", 0),
		                patch.object(router_module.PermissionNotice, "notify", self.notify)]
		for p in self.patches :
			p.start()
		empty_queue()
		LogRouter.reset()
		self.channels = {}
		self.guild = SimpleNamespace(id=GUILD, me=object(), get_channel_or_thread=lambda i : self.channels.get(i),
		                             fetch_channel=AsyncMock(side_effect=http_error(discord.NotFound, 404)))
		for channel_id in (DEFAULT, OWN) :
			self.channel(channel_id)

	def tearDown(self) :
		empty_queue()
		LogRouter.reset()
		for p in self.patches :
			p.stop()
		ConfigData().data.pop(str(GUILD), None)
		drop_bot_database()

	def channel(self, channel_id, **denied) :
		permissions = discord.Permissions.all()
		permissions.update(**denied)
		channel = MagicMock(spec=discord.TextChannel, id=channel_id, mention=f"<#{channel_id}>", guild=self.guild)
		channel.permissions_for.return_value = permissions
		channel.send = AsyncMock()
		self.channels[channel_id] = channel
		return channel

	def set(self, key, value) :
		ConfigData().add_key(GUILD, key, value, overwrite=True)

	def switch(self, on=True) :
		Modules.set_enabled(GUILD, Modules.LOGGING, on)

	async def drain(self) :
		for _ in range(200) :
			await asyncio.sleep(0.001)
			if Queue().empty() and not any(box.timer for box in LogRouter._outboxes.values()) :
				return
			await Queue().start()
		self.fail("the queue never emptied")

	def sent(self, channel_id) -> list[str] :
		"""The text of every message: that of its embeds, or its own."""
		return [self.text(call) for call in self.channels[channel_id].send.call_args_list]

	@staticmethod
	def text(call) -> str :
		return "\n".join(embed.description for embed in call.kwargs["embeds"]) if "embeds" in call.kwargs else call.args[0]


class TestRouting(LogTestCase) :

	async def test_each_category_has_its_channel_or_the_default(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)
		for number, category in enumerate(LogCategory) :
			with self.subTest(category) :
				own = 14100 + number
				self.channel(own)
				self.assertTrue(LogRouter.post(self.guild, category, LogEntry(f"first {category}")))
				self.set(CHANNEL_KEYS[category], own)
				self.assertTrue(LogRouter.post(self.guild, category, LogEntry(f"second {category}")))
				await self.drain()
				self.assertEqual(self.sent(DEFAULT)[-1], f"first {category}")
				self.assertEqual(self.sent(own), [f"second {category}"])

	async def test_nothing_without_a_channel_or_outside_a_server(self) :
		self.switch()
		self.assertFalse(LogRouter.post(self.guild, LogCategory.VOICE, LogEntry("x")))
		self.assertFalse(LogRouter.post(None, LogCategory.VOICE, LogEntry("x")))
		self.assertTrue(Queue().empty())

	async def test_the_older_logs_carry_over_until_the_module_is_switched(self) :
		self.set(ConfigMapping.AUTOMOD_LOG, OWN)
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)
		entry = LogEntry("hit")
		self.assertFalse(LogRouter.post(self.guild, LogCategory.MODERATION, entry), "new logs don't start by themselves")
		self.assertTrue(LogRouter.post(self.guild, LogCategory.MODERATION, entry, carry_over=True))
		self.assertFalse(LogRouter.post(self.guild, LogCategory.BOT_SETTINGS, entry, carry_over=True),
		                 "the default channel belongs to the module")
		self.switch(False)
		self.assertFalse(LogRouter.post(self.guild, LogCategory.MODERATION, entry, carry_over=True), "switched off is off")
		self.switch()
		self.assertTrue(LogRouter.post(self.guild, LogCategory.MODERATION, entry))
		await self.drain()
		self.assertEqual(self.sent(OWN), ["hit\nhit"])

	async def test_nobody_is_pinged(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)
		LogRouter.post(self.guild, LogCategory.MEMBERS, LogEntry("@everyone <@1> <@&2>"))
		await self.drain()
		allowed = self.channels[DEFAULT].send.call_args.kwargs["allowed_mentions"]
		self.assertEqual(allowed.to_dict(), discord.AllowedMentions.none().to_dict())


class TestIgnored(LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)

	def post(self, **about) -> bool :
		return LogRouter.post(self.guild, LogCategory.MESSAGES, LogEntry("x", **about))

	async def test_channels_threads_and_categories(self) :
		channel = SimpleNamespace(id=5, category_id=6)
		thread = MagicMock(spec=discord.Thread, id=7, parent_id=5)
		thread.parent = channel
		# discord.py raises here when the thread's channel isn't cached.
		type(thread).category_id = property(lambda _ : 1 / 0)
		orphan = MagicMock(spec=discord.Thread, id=8, parent_id=9)
		orphan.parent = None
		for ignored, skipped in ((5, (channel, thread)), (6, (channel, thread)), (7, (thread,)), (9, (orphan,))) :
			ConfigData().set_id_list(GUILD, ConfigMapping.LOG_IGNORED_CHANNELS, {ignored})
			for target in (channel, thread, orphan) :
				self.assertEqual(self.post(channel=target), target not in skipped, (ignored, target.id))

	async def test_roles_users_and_bots(self) :
		ConfigData().add_to_id_list(GUILD, ConfigMapping.LOG_IGNORED_ROLES, 20)
		ConfigData().add_to_id_list(GUILD, ConfigMapping.LOG_IGNORED_USERS, 21)
		ConfigData().add_to_id_list(GUILD, ConfigMapping.LOG_IGNORED_BOTS, 22)
		self.assertFalse(self.post(member=SimpleNamespace(id=1, roles=[SimpleNamespace(id=20)])))
		self.assertFalse(self.post(member=SimpleNamespace(id=21)))
		self.assertFalse(self.post(member=SimpleNamespace(id=22)))
		self.assertTrue(self.post(member=SimpleNamespace(id=23, roles=[SimpleNamespace(id=24)])))
		self.assertTrue(self.post())


class TestCombining(LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)

	def post(self, text, **more) -> bool :
		return LogRouter.post(self.guild, LogCategory.SERVER, LogEntry(text, **more))

	async def test_a_burst_becomes_a_few_messages(self) :
		lines = [f"event {n} {'x' * 30}" for n in range(200)]
		for line in lines :
			self.post(line)
		self.assertTrue(Queue().empty(), "waits for more entries first")
		await asyncio.sleep(0.01)
		self.assertEqual(len(Queue().low_priority_queue), 1, "one task for the channel, in the low lane")
		self.assertEqual(len(Queue().get_queue_items()), 1)
		await self.drain()
		messages = self.sent(DEFAULT)
		self.assertLessEqual(len(messages), 6)
		self.assertTrue(all(len(m) <= MAX_EMBEDS_TEXT for m in messages))
		self.assertEqual(STAMP.sub("", "\n".join(messages)).split("\n"), lines, "nothing lost, in order")

	async def test_waiting_entries_are_capped_and_counted(self) :
		for n in range(MAX_PENDING + 7) :
			self.assertEqual(self.post("x"), n < MAX_PENDING)
		await self.drain()
		self.assertIn("7 more entries were left out", self.sent(DEFAULT)[-1])
		self.assertEqual(STAMP.sub("", "\n".join(self.sent(DEFAULT))).split("\n").count("x"), MAX_PENDING)
		self.assertEqual(LogRouter._outboxes, {})

	async def test_logging_goes_on_after_the_queue_was_emptied(self) :
		self.post("one")
		await asyncio.sleep(0.01)
		empty_queue()  # /restart_queue empty:true
		self.post("two")
		await self.drain()
		self.assertEqual(self.sent(DEFAULT), ["one\ntwo"])

	async def test_long_entries_are_split_between_lines(self) :
		self.assertEqual(split_text("a" * 1000 + "\n" + "b" * 1000), ["a" * 1000, "b" * 1000])
		self.assertEqual("".join(split_text("a" * 5000)), "a" * 5000)
		self.assertEqual([len(p) for p in split_text("a" * (MAX_TEXT + 1))], [MAX_TEXT, 1])
		self.assertEqual(split_text("short"), ["short"])

	async def test_files(self) :
		self.post("one", file=("a.txt", b"a"))
		self.post("two", file=("b.txt", b"b"))
		with patch.object(router_module, "MAX_FILE_BYTES", 5) :
			self.post("three", file=("c.txt", b"123456"))
		await self.drain()
		call = self.channels[DEFAULT].send.call_args
		self.assertEqual([f.filename for f in call.kwargs["files"]], ["a.txt", "b.txt"])
		self.assertIn("c.txt is too big", self.text(call))

	async def test_at_most_ten_files_a_message(self) :
		for n in range(12) :
			self.post(str(n), file=(f"{n}.txt", b"a"))
		await self.drain()
		self.assertEqual([len(c.kwargs["files"]) for c in self.channels[DEFAULT].send.call_args_list], [10, 2])

	async def test_an_entry_with_buttons_gets_its_own_message(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)
		view = discord.ui.View()
		for entry in (LogEntry("one"), LogEntry("two", view=view, file=("a.png", b"x")), LogEntry("three")) :
			LogRouter.post(self.guild, LogCategory.MEMBERS, entry)
		await self.drain()
		self.assertEqual(self.sent(DEFAULT), ["one", "two", "three"])
		sent = [call.kwargs for call in self.channels[DEFAULT].send.call_args_list]
		self.assertEqual([call.get("view") for call in sent], [None, view, None])
		self.assertEqual([len(call.get("files", ())) for call in sent], [0, 1, 0])

	async def test_a_channel_of_its_own(self) :
		self.set(ConfigMapping.AUTOMOD_LOG, DEFAULT)
		options = {"carry_over" : True, "own_channel" : ConfigMapping.AUTOMOD_WARN_LOG}
		LogRouter.post(self.guild, LogCategory.MODERATION, LogEntry("a"), **options)
		self.set(ConfigMapping.AUTOMOD_WARN_LOG, OWN)
		LogRouter.post(self.guild, LogCategory.MODERATION, LogEntry("b"), **options)
		await self.drain()
		self.assertEqual((self.sent(DEFAULT), self.sent(OWN)), (["a"], ["b"]))

	async def test_without_attach_files_the_text_still_arrives(self) :
		channel = self.channel(DEFAULT, attach_files=False)
		self.post("one", file=("a.txt", b"a"))
		await self.drain()
		self.assertIn("one\n", self.text(channel.send.call_args))
		self.assertNotIn("files", channel.send.call_args.kwargs)
		self.assertEqual(self.notify.await_args.kwargs["missing"], ["attach_files"])


class TestEmbeds(LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)

	async def test_every_entry_is_an_embed_in_the_colour_of_its_category(self) :
		for category in LogCategory :
			LogRouter.post(self.guild, category, LogEntry(f"about {category}"))
		await self.drain()
		self.channels[DEFAULT].send.assert_awaited_once()
		call = self.channels[DEFAULT].send.call_args
		self.assertEqual(call.args, ())
		self.assertNotIn("suppress_embeds", call.kwargs, "it would hide them")
		self.assertEqual([embed.description for embed in call.kwargs["embeds"]], [f"about {c}" for c in LogCategory])
		self.assertEqual([embed.colour for embed in call.kwargs["embeds"]], [COLOURS[c] for c in LogCategory])
		self.assertTrue(all(embed.timestamp for embed in call.kwargs["embeds"]))

	async def test_a_burst_shares_embeds_within_a_category(self) :
		for n in range(40) :
			LogRouter.post(self.guild, LogCategory.MEMBERS if n < 20 else LogCategory.VOICE, LogEntry(str(n)))
		await self.drain()
		self.channels[DEFAULT].send.assert_awaited_once()
		embeds = self.channels[DEFAULT].send.call_args.kwargs["embeds"]
		self.assertEqual([STAMP.sub("", embed.description).split("\n") for embed in embeds],
		                 [[str(n) for n in range(20)], [str(n) for n in range(20, 40)]])

	async def test_entries_keep_the_time_they_were_logged(self) :
		start = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
		for count in (3, 30) :  # an embed each, and one embed for all
			with self.subTest(count), patch.object(router_module.discord.utils, "utcnow") as now :
				times = [start + timedelta(minutes=n) for n in range(count)]
				for when in times :
					now.return_value = when
					LogRouter.post(self.guild, LogCategory.SERVER, LogEntry("x"))
				now.return_value = start + timedelta(days=1)  # sent much later
				await self.drain()
				embeds = self.channels[DEFAULT].send.call_args.kwargs["embeds"]
				if count == 3 :
					self.assertEqual([embed.timestamp for embed in embeds], times)
				else :
					self.assertEqual([int(unix) for unix in STAMP.findall(embeds[0].description)],
					                 [int(when.timestamp()) for when in times])

	async def test_messages_stay_within_discords_limits(self) :
		for n in range(60) :
			LogRouter.post(self.guild, list(LogCategory)[n % 6], LogEntry("x" * (n * 60 + 1)))
		await self.drain()
		for call in self.channels[DEFAULT].send.call_args_list :
			self.assertLessEqual(len(call.kwargs["embeds"]), 10)
			self.assertLessEqual(sum(len(embed) for embed in call.kwargs["embeds"]), 6000)
		self.assertEqual("".join(self.sent(DEFAULT)).count("x"), sum(n * 60 + 1 for n in range(60)))

	async def test_without_embed_links_the_text_is_posted(self) :
		channel = self.channel(DEFAULT, embed_links=False)
		for letter in "abc" :
			LogRouter.post(self.guild, LogCategory.SERVER, LogEntry(letter * 1500, file=(f"{letter}.txt", b"x")))
		await self.drain()
		self.assertEqual(self.sent(DEFAULT), [letter * 1500 for letter in "abc"])
		self.assertEqual([len(call.kwargs.get("files", ())) for call in channel.send.call_args_list], [0, 0, 3])
		self.assertTrue(all(call.kwargs["suppress_embeds"] for call in channel.send.call_args_list))
		self.assertEqual(self.notify.await_args.kwargs["missing"], ["embed_links"])

	async def test_a_layout_is_sent_without_an_embed(self) :
		view = discord.ui.LayoutView()
		LogRouter.post(self.guild, LogCategory.MODERATION, LogEntry("", view=view))
		await self.drain()
		call = self.channels[DEFAULT].send.call_args
		self.assertEqual((call.args, call.kwargs["view"]), ((None,), view))
		self.assertNotIn("embeds", call.kwargs)


class TestBrokenChannel(LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, DEFAULT)

	async def burst(self, text="x") -> bool :
		posted = LogRouter.post(self.guild, LogCategory.SERVER, LogEntry(text))
		await self.drain()
		return posted

	async def test_a_deleted_channel_is_looked_up_once(self) :
		del self.channels[DEFAULT]
		for _ in range(5) :
			await self.burst()
		self.guild.fetch_channel.assert_awaited_once_with(DEFAULT)
		self.assertEqual(LogRouter._outboxes, {}, "nothing keeps waiting for it")
		self.channel(DEFAULT)
		self.assertFalse(await self.burst())
		with patch.object(router_module, "BLOCK_SECONDS", 0) :
			LogRouter._block(self.guild, DEFAULT, "test")
		self.assertTrue(await self.burst("back"), "tried again after the hour")
		self.assertEqual(self.sent(DEFAULT), ["back"])

	async def test_a_channel_that_refuses_is_asked_once(self) :
		for error in (http_error(discord.Forbidden, 403), http_error(discord.NotFound, 404)) :
			LogRouter.reset()
			channel = self.channel(DEFAULT)
			channel.send.side_effect = error
			for _ in range(5) :
				await self.burst("y" * 3000)
			channel.send.assert_awaited_once()

	async def test_missing_permissions_tell_staff_without_asking_discord(self) :
		channel = self.channel(DEFAULT, send_messages=False)
		await self.burst()
		channel.send.assert_not_awaited()
		self.guild.fetch_channel.assert_not_awaited()
		self.assertEqual(self.notify.await_args.kwargs["missing"], ["send_messages"])
		channel = self.channel(DEFAULT)
		await self.burst("fixed")
		channel.send.assert_awaited_once()

	async def test_another_error_loses_one_message_only(self) :
		channel = self.channels[DEFAULT]
		channel.send.side_effect = [http_error(discord.HTTPException, 500), None]
		self.assertTrue(await self.burst("lost"))
		self.assertTrue(await self.burst("next"))
		self.assertEqual(self.sent(DEFAULT), ["lost", "next"], "not sent again")

	async def test_a_channel_that_cannot_hold_messages(self) :
		self.channels[DEFAULT] = MagicMock(spec=discord.CategoryChannel, id=DEFAULT)
		self.assertTrue(await self.burst())
		self.assertFalse(await self.burst())

	async def test_post_never_raises(self) :
		with patch.object(ConfigData, "get_guild", side_effect=RuntimeError("database gone")), \
				self.assertLogs(level="ERROR") as logs :
			self.assertFalse(LogRouter.post(self.guild, LogCategory.SERVER, LogEntry("private text")))
		self.assertNotIn("private text", "".join(logs.output))

	def test_post_works_off_the_event_loop(self) :
		self.assertTrue(LogRouter.post(self.guild, LogCategory.SERVER, LogEntry("x")))
		self.assertEqual(len(Queue().low_priority_queue), 1)


class TestCommands(LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.switch()
		self.cog = ServerLogs(bot=None)

	async def call(self, name, *args, **kwargs) -> str :
		inter = MagicMock(guild=self.guild, user=SimpleNamespace(id=1, mention="<@1>"))
		inter.response.send_message, inter.followup.send = AsyncMock(), AsyncMock()
		args = [Choice(name=a, value=a) if isinstance(a, str) else a for a in args]
		await getattr(ServerLogs, name).callback(self.cog, inter, *args, **kwargs)
		inter.response.send_message.assert_awaited_once()
		calls = inter.response.send_message.call_args_list + inter.followup.send.call_args_list
		self.assertTrue(all(c.kwargs["ephemeral"] and len(c.args[0]) <= 2000 for c in calls))
		return "\n".join(c.args[0] for c in calls)

	async def test_set_show_and_clear_a_channel(self) :
		self.assertIn("**Default**: not set", await self.call("channel"))
		self.assertIn("now goes to <#14010>", await self.call("channel", "default", self.channels[DEFAULT]))
		await self.call("channel", "moderation", self.channels[OWN])
		self.assertEqual(LogRouter.channel_id(GUILD, ConfigMapping.AUTOMOD_LOG), OWN)
		overview = await self.call("channel")
		self.assertIn("**Moderation**: <#14011>", overview)
		self.assertIn("**Voice**: the default channel", overview)
		del self.channels[OWN]
		self.assertIn("can't find (`14011`)", await self.call("channel"))
		self.assertIn("goes to the default", await self.call("channel", "moderation"))
		self.assertIsNone(LogRouter.channel_id(GUILD, ConfigMapping.AUTOMOD_LOG))
		self.assertIn("no channel set", await self.call("channel", "moderation"))

	async def test_a_channel_the_bot_cannot_post_in_is_refused(self) :
		answer = await self.call("channel", "default", self.channel(OTHER, send_messages=False))
		self.assertIn("**Send Messages**", answer)
		self.assertIsNone(LogRouter.channel_id(GUILD, ConfigMapping.LOG_CHANNEL))

	async def test_picking_a_blocked_channel_tries_it_again(self) :
		LogRouter._block(self.guild, DEFAULT, "test")
		await self.call("channel", "default", self.channels[DEFAULT])
		self.assertTrue(LogRouter.post(self.guild, LogCategory.VOICE, LogEntry("x")))

	async def test_ignore_lists(self) :
		self.assertIn("Nothing", await self.call("ignore", "list"))
		self.assertIn("Pick a", await self.call("ignore", "add"))
		await self.call("ignore", "add", channel=SimpleNamespace(id=30), role=SimpleNamespace(id=31),
		                user=SimpleNamespace(id=32, bot=False))
		await self.call("ignore", "add", user=SimpleNamespace(id=33, bot=True))
		self.assertIn("already", await self.call("ignore", "add", user=SimpleNamespace(id=33, bot=True)))
		stored = [ConfigData().get_id_list(GUILD, key) for key in (
			ConfigMapping.LOG_IGNORED_CHANNELS, ConfigMapping.LOG_IGNORED_ROLES, ConfigMapping.LOG_IGNORED_USERS,
			ConfigMapping.LOG_IGNORED_BOTS)]
		self.assertEqual(stored, [{30}, {31}, {32}, {33}])
		listed = await self.call("ignore", "list")
		for text in ("<#30>", "<@&31>", "<@32>", "<@33>") :
			self.assertIn(text, listed)
		self.assertIn("logged again", await self.call("ignore", "remove", role=SimpleNamespace(id=31)))
		self.assertIn("logged again", await self.call("ignore", "remove", target_id="30"), "a deleted channel")
		self.assertIn("Pick a", await self.call("ignore", "remove", target_id="999"))
		self.assertEqual(ConfigData().get_id_list(GUILD, ConfigMapping.LOG_IGNORED_CHANNELS), set())

	async def test_a_full_list(self) :
		full = {10 ** 19 + n for n in range(MAX_IGNORED)}
		ConfigData().set_id_list(GUILD, ConfigMapping.LOG_IGNORED_USERS, full)  # fits the column
		self.assertIn("full", await self.call("ignore", "add", user=SimpleNamespace(id=1, bot=False)))
		self.assertEqual(ConfigData().get_id_list(GUILD, ConfigMapping.LOG_IGNORED_USERS), full)
		self.assertIn(str(max(full)), await self.call("ignore", "list"))

	def test_every_category_can_be_set(self) :
		self.assertEqual(set(LOG_KEYS), {"default", *LogCategory})
		self.assertEqual(ServerLogs.module, Modules.LOGGING)

	def test_the_commands_need_manage_server(self) :
		for command in (ServerLogs.channel, ServerLogs.ignore) :
			with self.assertRaises(discord.app_commands.MissingPermissions) :
				for check in command.checks :
					check(SimpleNamespace(permissions=discord.Permissions.none(), guild=self.guild))


if __name__ == "__main__" :
	unittest.main()
