"""Tests for autoresponders (classes/automation/Autoresponders.py, /autoresponder, overhaul item 06-5).

A matching message gets one answer within the cooldown, bots and messages that automod removed get none, and the free
limit holds. Runs against the test database; Discord is stubbed and the queue is drained by hand.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice

from database.database import create_bot_database, drop_bot_database

# Importing the cogs runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.automation import Autoresponders, Embeds, common  # noqa: E402
from classes.automation.Actions import Reply  # noqa: E402
from classes.automation.Autoresponders import FREE_LIMIT, respond  # noqa: E402
from classes.automation.common import Refused  # noqa: E402
from classes.automod import Engine  # noqa: E402
from classes.discordcontrollers.forum.AutoMod import AutoMod  # noqa: E402
from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.AutoresponderTransactions import AutoresponderTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from listeners import ThreadAutoMod as forum_listener  # noqa: E402
from listeners.AutoModListener import AutoModListener  # noqa: E402
from modules.Autoresponders import AutoresponderCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from views.automation.AnswerModal import AnswerModal, TryAgain  # noqa: E402
from views.automation.AutoresponderPanel import AutoresponderPanel  # noqa: E402

GUILD, OTHER_GUILD, AUTHOR, STAFF = 1801, 1802, 2, 3
CHANNEL, ELSEWHERE, FORUM, POST = 50, 51, 52, 53
ROLE = 40


def run(coro) :
	return asyncio.run(coro)


def clear_queue() :
	for task in Queue().get_queue_items() :
		task.close()
	Queue().clear()


def drain() :
	async def go() :
		while not Queue().empty() :
			await Queue().start()

	run(go())


class AutoresponderTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		StaffScopes.clear_cache()
		clear_queue()
		self.addCleanup(drop_bot_database)
		self.addCleanup(clear_queue)
		self.addCleanup(patch.stopall)
		self.config = {Modules.get(Modules.AUTOMATION).key : "ENABLED"}
		patch.dict(ConfigData().data, {str(GUILD) : self.config, str(OTHER_GUILD) : {}}).start()
		patch.dict(Autoresponders._cache, clear=True).start()
		patch.dict(Autoresponders._answered, clear=True).start()
		patch.object(AccessControl(), "premium", []).start()
		self.changes = []
		patch.object(common.ConfigUtils, "log_change", side_effect=self.log).start()
		self.now = 1000.0
		patch.object(Autoresponders, "monotonic", side_effect=lambda : self.now).start()
		self.guild = MagicMock(id=GUILD, member_count=7, owner_id=1)
		self.guild.name = "Home"
		self.guild.get_role = lambda i : None
		self.guild.get_channel = lambda i : None
		self.guild.get_channel_or_thread = lambda i : None
		self.channel = self.make_channel()
		self.staff = SimpleNamespace(id=STAFF, name="staff", mention=f"<@{STAFF}>", guild=self.guild, roles=[],
		                             guild_permissions=discord.Permissions(manage_guild=True))

	async def log(self, guild, changes, user_name=None) :
		self.changes.append(changes)

	def make_channel(self, channel_id=CHANNEL) :
		channel = MagicMock(spec=discord.TextChannel, id=channel_id, guild=self.guild)
		channel.permissions_for = lambda who : discord.Permissions.all()
		channel.send = AsyncMock()
		return channel

	def message(self, text="hello there", channel=None, roles=(), bot=False, webhook_id=None, guild=None,
	            kind=discord.MessageType.default) :
		author = SimpleNamespace(id=AUTHOR, name="ann", mention=f"<@{AUTHOR}>", bot=bot,
		                         roles=[SimpleNamespace(id=i) for i in roles])
		message = MagicMock(spec=discord.Message, id=9, content=text, channel=channel or self.channel, author=author,
		                    webhook_id=webhook_id, type=kind)
		message.guild = guild or self.guild
		return message

	def add(self, name="greet", match="contains", pattern="hello", text="Hi {user}", **limits) :
		return Autoresponders.add(self.guild, name, match, pattern, Reply(text), **limits)

	def answers(self, message=None, channel=None) :
		"""What the bot posts for one message."""
		channel = channel or self.channel
		channel.send.reset_mock()
		respond(message or self.message(channel=channel))
		drain()
		return [call.args[0] for call in channel.send.await_args_list]


class TestAnswering(AutoresponderTestCase) :

	def test_a_match_is_answered_and_the_rest_is_not(self) :
		self.add()
		self.assertEqual(self.answers(self.message("bye")), [])
		self.assertEqual(self.answers(), [f"Hi <@{AUTHOR}>"])
		allowed = self.channel.send.await_args.kwargs["allowed_mentions"]
		self.assertEqual((allowed.everyone, allowed.roles, [u.id for u in allowed.users], allowed.replied_user),
		                 (False, False, [AUTHOR], False))

	def test_cooldown_per_autoresponder(self) :
		self.add(cooldown=30)
		self.assertEqual(len(self.answers()), 1)
		self.now += 29
		self.assertEqual(self.answers(), [])
		self.now += 1
		self.assertEqual(len(self.answers()), 1)

	def test_a_computer_that_just_started(self) :
		self.now = 0.5
		self.add()
		self.assertEqual(len(self.answers()), 1)

	def test_one_answer_per_message(self) :
		self.add("first", text="1")
		self.add("second", text="2")
		self.assertEqual(self.answers(), ["1"])
		self.assertEqual(self.answers(), ["2"], "the first is cooling down")
		self.assertEqual(self.answers(), [])

	def test_bots_webhooks_and_system_messages_get_none(self) :
		self.add()
		for message in (self.message(bot=True), self.message(webhook_id=5),
		                self.message(kind=discord.MessageType.premium_guild_subscription),
		                self.message(kind=discord.MessageType.auto_moderation_action)) :
			self.assertEqual(self.answers(message), [])
		self.assertEqual(len(self.answers(self.message(kind=discord.MessageType.reply))), 1)

	def test_a_direct_message(self) :
		message = self.message()
		message.guild = None
		self.assertFalse(respond(message))

	def test_module_off_or_channel_ignored(self) :
		self.add()
		with patch.dict(self.config, {ConfigMapping.IGNORED_CHANNELS.value : str(CHANNEL)}) :
			self.assertEqual(self.answers(), [])
		with patch.dict(self.config, {Modules.get(Modules.AUTOMATION).key : "DISABLED"}) :
			self.assertEqual(self.answers(), [])
		self.assertEqual(len(self.answers()), 1)

	def test_channels_and_roles(self) :
		self.add(channels=[ELSEWHERE], roles=[ROLE])
		there = self.make_channel(ELSEWHERE)
		self.assertEqual(self.answers(self.message(roles=[ROLE])), [])
		self.assertEqual(self.answers(self.message(channel=there), there), [])
		self.assertEqual(len(self.answers(self.message(channel=there, roles=[ROLE]), there)), 1)

	def test_a_saved_embed(self) :
		embed = Embeds.create(GUILD, "welcome", {"title" : "Hi {user_name}"}, STAFF)
		Autoresponders.add(self.guild, "greet", "exact", "hello", Reply(None, embed.id))
		self.assertEqual(self.answers(self.message("HELLO")), [None])
		self.assertEqual(self.channel.send.await_args.kwargs["embed"].title, "Hi ann")
		with self.assertRaisesRegex(Refused, "autoresponders: `greet`") :
			Embeds.delete(GUILD, embed.id)

	def test_changes_work_at_once(self) :
		self.add()
		self.answers()
		Autoresponders.change(self.guild, "greet", reply=Reply("New"))
		self.assertEqual(self.answers(), ["New"], "a change also ends the cooldown")
		Autoresponders.change(self.guild, "greet", enabled=False)
		self.assertEqual(self.answers(), [])
		Autoresponders.change(self.guild, "greet", enabled=True)
		Autoresponders.remove(GUILD, "greet")
		self.assertEqual(self.answers(), [])

	def test_another_server(self) :
		self.add()
		other = MagicMock(id=OTHER_GUILD)
		with patch.dict(ConfigData().data[str(OTHER_GUILD)], self.config) :
			self.assertEqual(self.answers(self.message(guild=other)), [])

	def test_a_stored_pattern_that_no_longer_works_is_skipped(self) :
		AutoresponderTransactions().add(GUILD, "old", match_type="regex", pattern="(hello", reply="x")
		self.add()
		with self.assertLogs(level="WARNING") :
			self.assertEqual(self.answers(), [f"Hi <@{AUTHOR}>"])


class TestAutomodFirst(AutoresponderTestCase) :
	"""Forum automod decides first in a registered forum; a message it removes gets no answer."""

	def setUp(self) :
		super().setUp()
		self.config[Modules.get(Modules.FORUMS).key] = "ENABLED"
		self.config[Modules.get(Modules.AUTOMOD).key] = "ENABLED"
		Engine.reset()
		forum = MagicMock(spec=discord.ForumChannel, id=FORUM, guild=self.guild)
		self.thread = MagicMock(spec=discord.Thread, id=POST, parent_id=FORUM, guild=self.guild)
		self.thread.parent = forum
		self.thread.permissions_for = lambda who : discord.Permissions.all()
		self.thread.send = AsyncMock()
		automod = AutoMod()
		patch.dict(automod._cache, {GUILD : [FORUM]}).start()
		self.verdict = patch.object(automod, "run", AsyncMock(return_value=True)).start()
		self.add()

	def post(self, channel, message_id=9) :
		"""Every listener gets the message, as in the running bot."""
		message = self.message(channel=channel)
		message.id = message_id
		Engine.reset()
		channel.send.reset_mock()
		Autoresponders.forget(GUILD)
		bot = SimpleNamespace(user=SimpleNamespace(id=99))
		run(AutoModListener(bot).on_message(message))
		with patch.object(forum_listener.PostCompanion, "start", AsyncMock()), \
				patch.object(forum_listener.TagRules, "on_new_post", AsyncMock()), \
				patch.object(forum_listener.Templates, "begin"), \
				patch.object(forum_listener, "ForumTransactions") as forums :
			forums.return_value.get.return_value = None
			run(forum_listener.ThreadAutoMod(bot).on_message(message))
			drain()
		return channel.send.await_count

	def test_a_message_automod_lets_through_is_answered_once(self) :
		for verdict in (True, None) :
			self.verdict.return_value = verdict
			self.assertEqual(self.post(self.thread), 1)
			self.assertEqual(self.post(self.thread, message_id=POST), 1, "the first message of a post")

	def test_a_message_automod_removed_is_not_answered(self) :
		self.verdict.return_value = False
		self.assertEqual(self.post(self.thread), 0)
		self.assertEqual(self.post(self.thread, message_id=POST), 0)

	def test_messages_automod_doesnt_look_at(self) :
		self.verdict.return_value = None
		self.assertEqual(self.post(self.channel), 1)
		AutoMod()._cache[GUILD] = []
		self.assertEqual(self.post(self.thread), 1, "a forum that isn't registered")
		self.config[Modules.get(Modules.FORUMS).key] = "DISABLED"
		self.assertEqual(self.post(self.thread), 1)


class TestSaving(AutoresponderTestCase) :

	def test_refused(self) :
		self.add()
		for wrong in ({"name" : "GREET"}, {"name" : "a`b"}, {"name" : "x", "pattern" : " "}, {"name" : "x", "text" : " "},
		              {"name" : "x", "match" : "regex", "pattern" : "(hello"}, {"name" : "x", "text" : "y" * 2001},
		              {"name" : "x", "channels" : list(range(26))}) :
			with self.subTest(wrong), self.assertRaises(Refused) :
				self.add(**wrong)
		for wrong in ({"pattern" : ""}, {"match_type" : "regex", "pattern" : "(hello"}, {"reply" : Reply()},
		              {"reply" : Reply(None, 999)}, {"roles" : list(range(26))}) :
			with self.subTest(wrong), self.assertRaises(Refused) :
				Autoresponders.change(self.guild, "greet", **wrong)
		self.assertEqual([(r.name, r.pattern, r.reply) for r in AutoresponderTransactions().for_server(GUILD)],
		                 [("greet", "hello", "Hi {user}")])

	def test_changing_only_the_match_type_checks_the_old_pattern(self) :
		self.add(pattern="(hello")
		with self.assertRaises(Refused) :
			Autoresponders.change(self.guild, "greet", match_type="regex")

	def test_the_cooldown_has_a_minimum(self) :
		self.assertEqual(self.add(cooldown=0).cooldown, 5)
		self.assertEqual(Autoresponders.change(self.guild, "greet", cooldown=10 ** 9).cooldown, 86400)

	def test_a_removed_one_cannot_be_changed(self) :
		with self.assertRaisesRegex(Refused, "removed") :
			Autoresponders.change(self.guild, "greet", enabled=False)

	def test_the_free_limit(self) :
		for number in range(FREE_LIMIT) :
			self.add(f"r{number}", pattern=f"word{number}.")
		with self.assertRaisesRegex(Refused, "Free servers can have 25") :
			self.add("one more")
		with patch.object(AccessControl(), "premium", [GUILD]) :
			self.add("one more", text="Premium")
			self.assertEqual(self.answers(), ["Premium"])
			self.now += 100
		self.assertEqual(self.answers(), [], "premium ended: the oldest 25 keep working")
		self.assertEqual(len(self.answers(self.message("word24."))), 1)

	def test_goes_with_the_server(self) :
		self.add()
		ServerTransactions().delete_permanent(GUILD)
		self.assertEqual(AutoresponderTransactions().for_server(GUILD), [])


class TestCommands(AutoresponderTestCase) :

	def setUp(self) :
		super().setUp()
		self.cog = AutoresponderCommands(None)

	def interaction(self, user=None) :
		inter = MagicMock(guild=self.guild, guild_id=GUILD, user=user or self.staff, channel=self.channel)
		for name in ("send_message", "edit_message", "send_modal") :
			setattr(inter.response, name, AsyncMock())
		inter.followup.send = AsyncMock()
		return inter

	def call(self, name, *args, user=None, **kwargs) :
		inter = self.interaction(user)

		async def go() :
			await getattr(AutoresponderCommands, name).callback(self.cog, inter, *args, **kwargs)

		run(go())
		for sent in inter.response.send_message.call_args_list + inter.followup.send.call_args_list :
			self.assertTrue(sent.kwargs["ephemeral"])
		return inter

	def said(self, inter) :
		return "\n".join(call.args[0] for call in inter.response.send_message.call_args_list)

	def submit(self, modal, text="", embed="") :
		inter = self.interaction()

		async def go() :
			modal.text._value, modal.embed._value = text, embed
			await modal.on_submit(inter)

		run(go())
		return inter

	def form(self, *args, **kwargs) -> AnswerModal :
		return self.call("add", *args, **kwargs).response.send_modal.await_args.args[0]

	def panel(self, name="greet") -> AutoresponderPanel :
		return self.call("edit", name).response.send_message.await_args.kwargs["view"]

	def press(self, item, values=None) :
		inter = self.interaction()

		async def go() :
			with patch.object(type(item), "values", values or [], create=True) :
				await item.callback(inter)

		run(go())
		return inter

	def row(self, name="greet") :
		return AutoresponderTransactions().by_name(GUILD, name)

	CONTAINS = Choice(name="contains", value="contains")

	def test_only_staff_with_the_scope(self) :
		member = SimpleNamespace(**{**vars(self.staff), "guild_permissions" : discord.Permissions(manage_messages=True)})
		for command in self.cog.walk_app_commands() :
			check, = command.checks
			self.assertTrue(check(self.interaction()), command.name)
			self.assertFalse(check(self.interaction(member)), command.name)

	def test_add(self) :
		inter = self.submit(self.form("Greet", self.CONTAINS, "hello", 60, channel=self.channel), "Hi")
		row = self.row()
		self.assertEqual((row.name, row.pattern, row.reply, row.cooldown, row.channel_ids), ("greet", "hello", "Hi", 60, [50]))
		self.assertIn("contains `hello`", self.said(inter))
		drain()
		self.assertEqual(self.changes, [{"autoresponder greet" : "added"}], "no pattern or answer in the log")

	def test_add_checks_before_the_form(self) :
		self.add()
		for args, word in ((("greet", self.CONTAINS, "x"), "already"), (("a`b", self.CONTAINS, "x"), "backtick"),
		                   (("new", Choice(name="regex", value="regex"), "(hello"), "regex")) :
			inter = self.call("add", *args)
			self.assertIn(word, self.said(inter))
			inter.response.send_modal.assert_not_awaited()

	def test_a_wrong_answer_can_be_corrected(self) :
		inter = self.submit(self.form("greet", self.CONTAINS, "hello"), "A long text", "no such embed")
		self.assertIn("no saved embed", self.said(inter))
		self.assertIsNone(self.row())
		view = inter.response.send_message.await_args.kwargs["view"]
		self.assertIsInstance(view, TryAgain)
		again = self.press(view.again).response.send_modal.await_args.args[0]
		self.assertEqual((again.text.default, again.embed.default), ("A long text", "no such embed"))
		Embeds.create(GUILD, "welcome", {"title" : "Hi"}, STAFF)
		self.submit(again, "A long text", "Welcome")
		self.assertIsNotNone(self.row().embed_id)

	def test_edit(self) :
		self.add()
		self.assertIn("starts with `hey`", self.said(self.call(
			"edit", "greet", Choice(name="starts with", value="starts_with"), "hey", 90)))
		self.assertEqual((self.row().match_type, self.row().pattern, self.row().cooldown), ("starts_with", "hey", 90))
		self.assertIn("can't be empty", self.said(self.call("edit", "greet", pattern=" ")))
		self.assertIn("no autoresponder", self.said(self.call("edit", "nope")))

	def test_the_panel(self) :
		self.add()
		self.press(self.panel().channels, [SimpleNamespace(id=CHANNEL), SimpleNamespace(id=ELSEWHERE)])
		self.press(self.panel().roles, [SimpleNamespace(id=ROLE)])
		self.assertEqual((self.row().channel_ids, self.row().role_ids), ([CHANNEL, ELSEWHERE], [ROLE]))
		self.press(self.panel().channels)
		self.assertEqual(self.row().channel_ids, [], "no channels: everywhere again")
		self.press(self.panel().switch)
		self.assertFalse(self.row().enabled)
		self.assertEqual(self.panel().switch.label, "Turn on")
		self.submit(self.press(self.panel().answer).response.send_modal.await_args.args[0], "New")
		self.assertEqual(self.row().reply, "New")

	def test_the_panel_shows_what_still_exists(self) :
		self.add(channels=[CHANNEL, ELSEWHERE], roles=[ROLE])
		self.guild.get_channel = lambda i : MagicMock(spec=discord.TextChannel, id=CHANNEL) if i == CHANNEL else None
		panel = self.panel()
		self.assertEqual([v.id for v in panel.channels.default_values], [CHANNEL])
		self.assertEqual(panel.roles.default_values, [])

	def test_list_and_remove(self) :
		self.assertIn("no autoresponders", self.said(self.call("list_all")))
		self.add(channels=[CHANNEL])
		self.assertIn("(1 of 25)", self.said(self.call("list_all")))
		self.assertIn("only some channels", self.said(self.call("list_all")))
		self.call("remove", "Greet")
		self.assertIsNone(self.row())

	def test_a_staff_group_limited_to_channels(self) :
		"""It can manage what works only in its channels, not what works in the whole server."""
		self.add("everywhere")
		self.add("elsewhere", channels=[ELSEWHERE])
		self.add("mine", channels=[CHANNEL])
		allowed = lambda member, scope, channel=None : channel is not None and channel.id == CHANNEL
		self.guild.get_channel_or_thread = lambda i : SimpleNamespace(id=i)
		with patch.object(Autoresponders, "has_scope", side_effect=allowed) :
			for name in ("everywhere", "elsewhere") :
				for command in ("edit", "remove") :
					self.assertIn("only works in some channels", self.said(self.call(command, name)))
			inter = self.call("add", "new", self.CONTAINS, "x")
			self.assertIn("Pick a `channel`", self.said(inter))
			self.submit(self.form("new", self.CONTAINS, "x", channel=self.channel), "Hi")
			self.assertIsNotNone(self.row("new"))
			for values in ([], [SimpleNamespace(id=ELSEWHERE)]) :
				self.press(self.panel("mine").channels, values)
			self.assertEqual(self.row("mine").channel_ids, [CHANNEL])

	def test_the_panel_is_for_one_person_who_is_still_allowed(self) :
		self.add()
		panel = self.panel()

		async def allowed(user) :
			return await panel.interaction_check(self.interaction(user))

		self.assertTrue(run(allowed(self.staff)))
		self.assertFalse(run(allowed(SimpleNamespace(id=99))))
		self.staff.guild_permissions = discord.Permissions.none()
		self.assertFalse(run(allowed(self.staff)))

	def test_the_longest_summary_fits_in_a_message(self) :
		self.add(text="*" * 2000, channels=[9 * 10 ** 18 + i for i in range(25)], roles=[8 * 10 ** 18 + i for i in range(25)])
		self.assertLessEqual(len(self.said(self.call("edit", "greet"))), 2000)


if __name__ == "__main__" :
	unittest.main()
