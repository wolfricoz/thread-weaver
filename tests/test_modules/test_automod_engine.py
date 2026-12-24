"""Tests for the automod engine (classes/automod/Engine.py, Rules.py, Infractions.py, /automod, overhaul item 03-4).

Rules run on new and edited messages with the right action, every hit is stored without the message, exemptions hold,
and forum automod works as before. Discord is stubbed; the rest runs against the test database.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice
from sqlalchemy.exc import OperationalError

from tests.test_modules.automod_helpers import AutomodTestCase, BOT, CATEGORY, CHANNEL, ELSEWHERE, FORBIDDEN, GUILD, \
	MEMBER, OTHER_GUILD, OWNER, ROLE, STAFF

from classes.automation import Autoresponders
from classes.automation.Actions import Reply
from classes.automation.common import Refused
from classes.automod import Engine, Infractions, Rules
from classes.automod.rules import Hit, Number, Rule, TYPES
from classes.discordcontrollers.forum.AutoMod import AutoMod
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.moderation import Cases
from classes.support import RetentionPolicy
from data.enums.AutoMod import Action
from database.database import AutomodInfractions
from database.transactions.AutoModInfractionTransactions import AutoModInfractionTransactions
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from listeners.AutoModListener import AutoModListener
from modules import AutoMod as command_module
from modules.AutoMod import AutoModCommands
from resources.configs.ConfigMapping import ConfigMapping
from views.automod.RulePanel import RulePanel

HOUR = timedelta(hours=1)


class Bad(Rule) :
	"""Breaks on messages with "bad" in them."""
	kind, label, help, says = "test_bad", "Bad", "Bad messages.", "Said something bad"
	fields = (Number("size", "Size", "How bad", 1, 1, 9),)

	def check(self, seen) :
		return Hit("the word") if "bad" in seen.text else None


class Burst(Bad) :
	"""Breaks on every message, as one offence."""
	kind, label, says, burst = "test_burst", "Burst", "Posted too much", 10

	def check(self, seen) :
		return Hit()


class Broken(Bad) :
	"""Always fails."""
	kind = "test_broken"

	def check(self, seen) :
		raise RuntimeError(seen.text)


class EngineTestCase(AutomodTestCase) :

	def setUp(self) :
		super().setUp()
		patch.dict(TYPES, {rule.kind : rule for rule in (Bad, Burst, Broken)}).start()


class TestActions(EngineTestCase) :

	async def test_each_action(self) :
		for action, deleted, cases in ((Action.LOG, 0, []), (Action.DELETE, 1, []), (Action.WARN, 1, ["warn"]),
		                               (Action.TIMEOUT, 1, ["timeout"]), (Action.KICK, 1, ["kick"])) :
			with self.subTest(action) :
				member = self.person(100 + deleted + len(self.logged))
				row = self.add("test_bad", action)
				verdict = await self.send(text="a bad word", author=member)
				self.assertEqual((verdict.removed, verdict.rules, verdict.acted), (action != Action.LOG, ("test_bad",), True))
				self.assertEqual(self.last.delete.await_count, deleted)
				self.assertEqual([case.type for case in self.cases(member.id)], cases)
				infraction, = self.infractions(member.id)
				self.assertEqual((infraction.action, infraction.rule_id, infraction.channel_id, infraction.rule_type),
				                 (action, row.id, CHANNEL, "test_bad"))
				self.assertEqual(infraction.case_id is not None, bool(cases))
				Rules.remove(GUILD, row.id)
		self.assertEqual(len(self.logged), 5)

	async def test_a_case_is_automatic_and_says_where(self) :
		self.add("test_bad", Action.TIMEOUT, HOUR)
		await self.send(text="bad")
		case, = self.cases()
		self.assertEqual((case.source, case.moderator_id, case.duration, case.evidence), ("automod", None, 3600, "the word"))
		self.assertEqual(case.reason, f"Said something bad in <#{CHANNEL}>")
		self.member.edit.assert_awaited_once()

	async def test_nothing_of_the_message_is_kept(self) :
		self.add("test_bad", Action.WARN)
		await self.send(text="a bad secret")
		columns = [str(getattr(row, c.name)) for row in (*self.infractions(), *self.cases()) for c in row.__table__.columns]
		self.assertFalse([value for value in columns if "secret" in value])
		self.assertNotIn("secret", self.logged[0].text)

	async def test_logged_once(self) :
		"""A case has an entry of its own, so automod doesn't add one, unless the case's isn't posted."""
		self.add("test_bad", Action.WARN)
		await self.send(text="bad")
		self.assertEqual(len(self.logged), 1)
		self.assertIn("warned (case #1), message deleted", self.logged[0].text)
		self.logging_on = True
		await self.send(text="bad")
		self.assertEqual(len(self.logged), 2)
		self.assertIn("case #2", self.logged[1].text)

	async def test_a_good_message(self) :
		self.add("test_bad")
		verdict = await self.send(text="fine")
		self.assertEqual((verdict.removed, verdict.acted, self.infractions(), self.logged), (False, False, [], []))
		self.assertFalse(Engine.acted_on(self.last.id))

	async def test_the_strongest_action_once_and_every_rule_stored(self) :
		log = self.add("test_bad", Action.LOG)
		short, long = self.add("test_bad", Action.TIMEOUT, HOUR), self.add("test_bad", Action.TIMEOUT, 2 * HOUR)
		await self.send(text="bad")
		case, = self.cases()
		self.assertEqual(case.duration, 7200)
		self.assertEqual({(i.rule_id, i.action, i.case_id) for i in self.infractions()},
		                 {(log.id, "log", None), (short.id, "delete", None), (long.id, "timeout", case.id)})

	async def test_a_burst_is_punished_once(self) :
		self.add("test_burst", Action.WARN)
		for _ in range(4) :
			await self.send(text="x")
			self.last.delete.assert_awaited_once()
		self.assertEqual(len(self.cases()), 1)
		self.assertEqual([i.action for i in self.infractions()], ["delete", "delete", "delete", "warn"])

	async def test_messages_from_before_the_timeout_dont_get_another(self) :
		self.add("test_bad", Action.TIMEOUT, HOUR)
		early = [self.message("bad") for _ in range(3)]
		for message in early :
			await Engine.check(message)
		await self.drain()
		self.assertEqual(len(self.cases()), 1)
		self.assertTrue(all(message.delete.await_count for message in early))
		later = self.message("bad")
		later.created_at = datetime.now(timezone.utc) + timedelta(hours=2)
		await self.send(later)
		self.assertEqual(len(self.cases()), 2)

	async def test_who_cannot_be_punished_still_loses_the_message(self) :
		self.add("test_bad", Action.TIMEOUT, HOUR)
		self.member.top_role = 99
		self.assertTrue(await self.removes("bad"))
		self.assertEqual((self.cases(), self.infractions()[0].action), ([], "delete"))
		self.assertIn("role isn't below mine", self.logged[0].text)

	async def test_without_permission_to_delete(self) :
		self.add("test_bad", Action.DELETE)
		message = self.message("bad")
		message.delete.side_effect = FORBIDDEN
		await self.send(message)
		self.assertEqual(self.notice.await_args.kwargs["missing"], ["manage_messages"])
		self.assertEqual(self.infractions()[0].action, "log")
		self.assertIn("couldn't delete", self.logged[0].text)

	async def test_a_database_that_fails(self) :
		self.add("test_bad", Action.DELETE)
		with patch.object(AutoModInfractionTransactions, "add", side_effect=OperationalError("x", {}, Exception())), \
				self.assertLogs(level="ERROR") :
			await self.send(text="bad")
		self.last.delete.assert_awaited_once()
		self.assertEqual(len(self.logged), 1)

	async def test_a_new_forum_post_goes_as_a_whole(self) :
		self.add("test_bad")
		post = self.make_channel(70, discord.Thread, parent_id=CHANNEL, parent=self.channel)
		post.delete = AsyncMock()
		await self.send(text="bad", channel=post, message_id=70)
		post.delete.assert_awaited_once()
		await self.send(text="bad", channel=post, message_id=70, edited=True)
		self.last.delete.assert_awaited_once()
		post.delete.assert_awaited_once()


class TestWho(EngineTestCase) :

	async def test_staff_bots_webhooks_and_system_messages(self) :
		self.add("test_bad")
		for options in ({"author" : self.person(STAFF, manage_messages=True)}, {"author" : self.person(OWNER, administrator=True)},
		                {"author" : self.person(9, bot=True)}, {"author" : self.guild.me},
		                {"kind" : discord.MessageType.pins_add}) :
			self.assertFalse(await self.removes("bad", **options), options)
		hook = self.message("bad", author=SimpleNamespace(id=5, bot=False))
		hook.webhook_id = 5
		self.assertFalse((await self.send(hook)).removed)

	async def test_someone_who_already_left(self) :
		self.add("test_bad", Action.WARN)
		self.assertTrue(await self.removes("bad", author=SimpleNamespace(id=MEMBER, bot=False, mention="x")))
		self.assertEqual(self.infractions()[0].action, "delete")

	async def test_exempt_roles_channels_threads_and_categories(self) :
		self.add("test_bad", roles=[ROLE], channels=[ELSEWHERE])
		self.assertFalse(await self.removes("bad", author=self.person(9, roles=[ROLE])))
		self.assertFalse(await self.removes("bad", channel=self.elsewhere))
		thread = self.make_channel(71, discord.Thread, parent_id=ELSEWHERE, parent=self.elsewhere)
		self.assertFalse(await self.removes("bad", channel=thread))
		self.assertTrue(await self.removes("bad"))
		Rules.change(GUILD, self.infractions()[0].rule_id, channels=[CATEGORY])
		self.assertFalse(await self.removes("bad", channel=self.make_channel(72, category_id=CATEGORY)))

	async def test_an_exemption_is_per_rule(self) :
		self.add("test_bad", roles=[ROLE])
		second = self.add("test_bad", Action.LOG)
		await self.send(text="bad", author=self.person(9, roles=[ROLE]))
		self.assertEqual([i.rule_id for i in self.infractions(9)], [second.id])

	async def test_exempt_role_for_other_features(self) :
		rows = [self.add("test_bad"), self.add("test_burst", roles=[ROLE])]
		self.assertEqual(Rules.exempt_role(GUILD, ROLE), 1)
		self.assertFalse(await self.removes("bad", author=self.person(9, roles=[ROLE])))
		self.assertEqual(Rules.exempt_role(GUILD, ROLE, exempt=False, rule_ids=[rows[0].id]), 1)
		self.assertTrue(await self.removes("bad", author=self.person(9, roles=[ROLE])))

	async def test_module_off_ignored_channel_and_other_server(self) :
		self.add("test_bad")
		with patch.dict(self.config, {ConfigMapping.IGNORED_CHANNELS.value : str(CHANNEL)}) :
			self.assertFalse(await self.removes("bad"))
		with patch.dict(self.config, {Modules.get(Modules.AUTOMOD).key : "DISABLED"}) :
			self.assertFalse(await self.removes("bad"))
		self.guild.id = OTHER_GUILD
		self.assertFalse(await self.removes("bad"))
		self.guild.id = GUILD
		self.assertTrue(await self.removes("bad"))
		message = self.message("bad")
		message.guild = None
		self.assertFalse((await self.send(message)).removed)


class TestJudging(EngineTestCase) :

	async def test_no_database_per_message(self) :
		self.add("test_bad")
		await self.send(text="fine")
		with patch.object(AutoModRuleTransactions, "createsession", side_effect=AssertionError("a query")) :
			for _ in range(3) :
				self.assertFalse(await self.removes("fine"))

	async def test_everyone_who_asks_gets_the_same_answer(self) :
		self.add("test_bad")
		message = self.message("bad")
		first, second = await Engine.check(message), await Engine.check(message)
		await self.drain()
		self.assertIs(first, second)
		self.assertEqual(len(self.infractions()), 1)
		self.assertTrue(Engine.acted_on(message.id))

	async def test_a_rule_that_fails_stops_only_itself(self) :
		self.add("test_broken")
		self.add("test_bad")
		with self.assertLogs(level="ERROR") as logs :
			self.assertTrue(await self.removes("bad secret"))
		self.assertNotIn("secret", "".join(logs.output))

	async def test_stored_rules_that_no_longer_work_are_skipped(self) :
		AutoModRuleTransactions().add(GUILD, rule_type="gone", settings="{}", action="delete")
		AutoModRuleTransactions().add(GUILD, rule_type="test_bad", settings="{", action="delete")
		self.add("test_bad")
		with self.assertLogs(level="WARNING") as logs :
			self.assertTrue(await self.removes("bad"))
		self.assertEqual(sum("can't be used" in line for line in logs.output), 2)

	async def test_when_the_rules_cannot_be_read(self) :
		self.add("test_bad")
		with patch.object(AutoModRuleTransactions, "for_server",
		                  side_effect=OperationalError("x", {}, Exception())) as read, self.assertLogs(level="ERROR") :
			for _ in range(3) :
				self.assertFalse(await self.removes("bad"))
			self.assertEqual(read.call_count, 1, "not again for every message")
		Rules._failed[GUILD] = 0
		self.assertTrue(await self.removes("bad"))

	async def test_handlers_hear_of_every_hit(self) :
		heard = []
		Engine.on_hit(lambda handled : 1 / 0)
		Engine.on_hit(heard.append)
		Engine.on_hit(heard.append)
		self.add("test_bad", Action.WARN)
		with self.assertLogs(level="ERROR") :
			await self.send(text="bad")
		self.assertEqual([(h.guild.id, h.member.id, h.rules, h.action) for h in heard],
		                 [(GUILD, MEMBER, ("test_bad",), Action.WARN)])

	async def test_memory_is_limited(self) :
		with patch.object(Engine, "REMEMBERED", 3) :
			self.add("test_bad", Action.LOG)
			for _ in range(5) :
				await self.send(text="bad")
			self.assertEqual((len(Engine._judged), len(Engine._acted)), (3, 3))


class TestListener(EngineTestCase) :
	"""New messages, edits, and the autoresponders behind automod."""

	def setUp(self) :
		super().setUp()
		self.listener = AutoModListener(None)
		self.config[Modules.get(Modules.AUTOMATION).key] = "ENABLED"
		patch.dict(Autoresponders._cache, clear=True).start()
		patch.dict(Autoresponders._answered, clear=True).start()
		Autoresponders.add(self.guild, "greet", "contains", "hello", Reply("Hi"))
		self.respond = patch.object(Autoresponders.Actions, "run").start()

	async def edit(self, before, after) :
		await self.listener.on_raw_message_edit(SimpleNamespace(guild_id=GUILD, cached_message=before, message=after))
		await self.drain()
		return after.delete.await_count

	async def test_edits(self) :
		self.add("test_bad")
		self.assertEqual(await self.edit(self.message("fine"), self.message("bad", edited=True)), 1)
		self.assertEqual(await self.edit(None, self.message("bad", edited=True)), 1, "a message from before the bot started")

	async def test_a_link_preview_is_not_an_edit(self) :
		self.add("test_bad")
		self.assertEqual(await self.edit(self.message("bad"), self.message("bad")), 0)
		old = self.message("bad")
		old.edited_at = datetime.now(timezone.utc) - timedelta(days=1)
		self.assertEqual(await self.edit(None, old), 0)
		self.assertEqual(await self.edit(None, self.message("bad")), 0)

	async def test_autoresponders_answer_what_may_stay(self) :
		self.add("test_bad")
		await self.listener.on_message(self.message("hello bad"))
		self.respond.assert_not_called()
		await self.listener.on_message(self.message("hello"))
		self.respond.assert_called_once()

	async def test_autoresponders_without_the_automod_module(self) :
		self.add("test_bad")
		self.config[Modules.get(Modules.AUTOMOD).key] = "DISABLED"
		await self.listener.on_message(self.message("hello bad"))
		self.respond.assert_called_once()

	async def test_a_direct_message(self) :
		message = self.message("hello")
		message.guild = None
		await self.listener.on_message(message)
		self.respond.assert_not_called()


class TestForumChecks(EngineTestCase) :
	"""The checks per forum run inside the engine, with their own settings and staff rule."""

	def setUp(self) :
		super().setUp()
		self.config[Modules.get(Modules.FORUMS).key] = "ENABLED"
		self.forum = self.make_channel(80, discord.ForumChannel)
		self.post = self.make_channel(81, discord.Thread, parent_id=80, parent=self.forum)
		self.post.name, self.post.delete = "Post", AsyncMock()
		patch.dict(AutoMod()._cache, {GUILD : [80]}).start()
		words = SimpleNamespace(pattern="spam")
		store = MagicMock()
		store.return_value.get.return_value = SimpleNamespace(minimum_characters=3, duplicates=True)
		store.return_value.get_patterns_by_type.side_effect = lambda forum, kind : [words] if kind == "BLACKLIST" else []
		patch("classes.discordcontrollers.forum.AutoMod.ForumTransactions", store).start()

	async def test_a_hit_is_removed_and_stored(self) :
		verdict = await self.send(text="spam here", channel=self.post)
		self.assertEqual((verdict.removed, verdict.forum, verdict.rules), (True, False, ("forum_blocked",)))
		self.last.delete.assert_awaited_once()
		infraction, = self.infractions()
		self.assertEqual((infraction.rule_type, infraction.rule_id, infraction.action), ("forum_blocked", None, "delete"))
		await self.send(text="x", channel=self.post, message_id=81)
		self.post.delete.assert_awaited_once()
		self.assertEqual(self.infractions()[0].rule_type, "forum_length")

	async def test_the_forum_part_needs_both_modules_and_a_registered_forum(self) :
		self.assertFalse(await self.removes("spam"), "not in a forum")
		for key in (Modules.FORUMS, Modules.AUTOMOD) :
			with patch.dict(self.config, {Modules.get(key).key : "DISABLED"}) :
				self.assertFalse(await self.removes("spam", channel=self.post), key)
		AutoMod()._cache[GUILD] = []
		self.assertFalse(await self.removes("spam", channel=self.post))

	async def test_the_servers_rules_go_first(self) :
		self.add("test_bad", Action.DELETE)
		await self.send(text="bad spam", channel=self.post)
		self.assertEqual([i.rule_type for i in self.infractions()], ["test_bad"])
		self.last.delete.assert_awaited_once()

	async def test_a_bot_is_checked_but_not_stored(self) :
		"""As before: only the forum's staff and webhooks are skipped."""
		self.assertTrue(await self.removes("spam", channel=self.post, author=self.person(9, bot=True)))
		self.assertEqual(self.infractions(9), [])
		self.assertFalse(await self.removes("spam", channel=self.post, author=self.person(STAFF, manage_channels=True)))


class TestInfractions(EngineTestCase) :

	def store(self, days, guild_id=GUILD, case_id=None) :
		AutoModInfractionTransactions().add([AutomodInfractions(
			server_id=guild_id, member_id=MEMBER, rule_type="test_bad", action="delete", channel_id=CHANNEL, case_id=case_id,
			created_at=datetime.now(timezone.utc) - timedelta(days=days))])

	def left(self, guild_id=GUILD) :
		return AutoModInfractionTransactions().count(guild_id, MEMBER)

	async def test_each_server_has_its_own_period(self) :
		for days in (20, 40, 364, 366, 729, 731) :
			self.store(days)
			self.store(days, OTHER_GUILD)
		ConfigData().data[str(OTHER_GUILD)]["AUTOMOD_RETENTION_DAYS"] = "30"
		purge = next(p for p in RetentionPolicy.registered() if p.name == "automod infractions")
		self.assertEqual((purge.run(purge.days), self.left(), self.left(OTHER_GUILD)), (8, 3, 1))
		self.config["AUTOMOD_RETENTION_DAYS"] = "99999"
		self.store(731)
		self.assertEqual(purge.run(purge.days), 1, "never longer than two years")

	async def test_with_a_case_it_stays_as_long_as_the_case(self) :
		self.add("test_bad", Action.WARN)
		await self.send(text="bad")
		self.store(900, case_id=self.cases()[0].id)
		Infractions.purge(730)
		self.assertEqual(self.left(), 2)
		Cases.CaseTransactions().delete(GUILD, 1)
		self.assertEqual(self.left(), 0)

	async def test_a_removed_rule_leaves_the_history(self) :
		row = self.add("test_bad")
		await self.send(text="bad")
		Rules.remove(GUILD, row.id)
		self.assertEqual([(i.rule_id, i.rule_type) for i in self.infractions()], [(None, "test_bad")])

	async def test_history(self) :
		self.assertEqual(Infractions.lines(self.guild, self.member), [])
		self.assertNotIn("### Automod", Cases.history_lines(self.guild, self.member))
		for days in range(25, 37) :
			self.store(days)
		first, *shown, more = Infractions.lines(self.guild, self.member)
		self.assertEqual((first, len(shown), more), ("**12** in all, **5** in the last 30 days", 10, "-# And 2 older."))
		self.assertIn(f"Bad in <#{CHANNEL}>: message deleted", shown[0])
		self.assertIn("### Automod", Cases.history_lines(self.guild, self.member))


class TestCommands(EngineTestCase) :

	def setUp(self) :
		super().setUp()
		self.staff = self.person(STAFF, manage_guild=True)
		self.cog = AutoModCommands(bot=None)
		self.changes = []
		for module in ("modules.AutoMod", "views.automod.RulePanel") :
			patch(f"{module}.log_change", side_effect=lambda i, what, change : self.changes.append((what, change))).start()
		patch.object(ConfigData(), "add_key", side_effect=lambda g, key, value, **_ : self.config.update({key : value})).start()

	async def call(self, command, *args, **options) :
		interaction = self.interaction(self.staff, self.guild)
		await getattr(command, "callback")(self.cog, interaction, *args, **options)
		return interaction

	async def fill(self, interaction, **typed) :
		"""Fills in the form a command or button opened; returns the interaction that sent it."""
		form = interaction.response.send_modal.await_args.args[0]
		for key, value in typed.items() :
			form.inputs[key]._value = value
		submitted = self.interaction(self.staff, self.guild)
		await form.on_submit(submitted)
		return submitted

	async def make(self, action="warn", **typed) :
		opened = await self.call(AutoModCommands.add, Choice(name="Bad", value="test_bad"), Choice(name="x", value=action))
		return await self.fill(opened, **typed)

	async def test_add(self) :
		done = await self.make(size="4")
		row, = AutoModRuleTransactions().for_server(GUILD)
		self.assertEqual((row.rule_type, json.loads(row.settings), row.action), ("test_bad", {"size" : 4}, "warn"))
		self.assertIsInstance(done.response.send_message.await_args.kwargs["view"], RulePanel)
		self.assertIn("Size: 4", done.response.send_message.await_args.args[0])
		self.assertEqual(self.changes, [(f"automod rule #{row.id} Bad", "added")])
		self.assertTrue(await self.removes("bad"))

	async def test_a_wrong_setting_can_be_corrected(self) :
		refused = await self.make(size="99")
		self.assertIn("1 to 9", refused.response.send_message.await_args.args[0])
		self.assertEqual(AutoModRuleTransactions().for_server(GUILD), [])
		again = self.interaction(self.staff, self.guild)
		await refused.response.send_message.await_args.kwargs["view"].again.callback(again)
		self.assertEqual(again.response.send_modal.await_args.args[0].inputs["size"].default, "99")

	async def test_durations(self) :
		for action, duration in (("warn", "1h"), ("timeout", "soon")) :
			answer = await self.call(AutoModCommands.add, Choice(name="Bad", value="test_bad"), Choice(name="x", value=action), duration)
			self.assertTrue(answer.response.send_message.await_args.args[0].startswith("❌"))
			answer.response.send_modal.assert_not_awaited()
		for wrong in ({"action" : "timeout", "duration" : timedelta(days=29)}, {"action" : "ban"}, {"kind" : "nothing"}) :
			with self.subTest(wrong), self.assertRaises(Refused) :
				Rules.add(GUILD, **{"kind" : "test_bad"} | wrong)
		self.assertEqual(Rules.add(GUILD, "test_bad", {}, "timeout").duration, 3600)

	async def test_edit(self) :
		row = self.add("test_bad", Action.TIMEOUT, HOUR)
		await self.call(AutoModCommands.edit, row.id, duration="2h")
		self.assertEqual(AutoModRuleTransactions().get(GUILD, row.id).duration, 7200)
		await self.call(AutoModCommands.edit, row.id, Choice(name="x", value="log"))
		self.assertIsNone(AutoModRuleTransactions().get(GUILD, row.id).duration)
		for args in ((row.id, None, "1h"), (99999, None, None)) :
			answer = await self.call(AutoModCommands.edit, *args)
			self.assertIn("❌", answer.response.send_message.await_args.args[0])

	async def test_the_panel(self) :
		row = self.add("test_bad")
		panel = RulePanel(self.staff, row)
		click = self.interaction(self.staff, self.guild)
		self.assertTrue(await panel.interaction_check(click))
		self.assertFalse(await panel.interaction_check(self.interaction(self.member, self.guild)))
		await panel._change(click, roles=[ROLE], channels=[CHANNEL])
		self.assertFalse(await self.removes("bad"))
		click = self.interaction(self.staff, self.guild)
		await panel.settings.callback(click)
		await self.fill(click, size="7")
		await panel.switch.callback(self.interaction(self.staff, self.guild))
		row = AutoModRuleTransactions().get(GUILD, row.id)
		self.assertEqual((json.loads(row.settings), row.enabled, row.role_ids, row.channel_ids),
		                 ({"size" : 7}, False, [ROLE], [CHANNEL]))
		self.assertEqual(Rules.for_server(GUILD), [])
		self.staff.guild_permissions = discord.Permissions.none()
		self.assertFalse(await panel.interaction_check(self.interaction(self.staff, self.guild)))

	async def test_list_and_remove(self) :
		self.assertIn("no automod rules", (await self.call(AutoModCommands.list_all)).response.send_message.await_args.args[0])
		row = self.add("test_bad", roles=[ROLE])
		view = (await self.call(AutoModCommands.list_all)).response.send_message.await_args.kwargs["view"]
		self.assertIn("skips 1 role", view.pages[0])
		choice, = await command_module._rules(self.interaction(self.staff, self.guild), "bad")
		self.assertEqual(choice.value, row.id)
		await self.call(AutoModCommands.remove, row.id)
		self.assertIn("no such rule", (await self.call(AutoModCommands.remove, row.id)).response.send_message.await_args.args[0])
		self.assertFalse(await self.removes("bad"))

	async def test_another_servers_rule(self) :
		row = Rules.add(OTHER_GUILD, "test_bad", {}, "delete")
		await self.call(AutoModCommands.remove, row.id)
		await self.call(AutoModCommands.edit, row.id, Choice(name="x", value="kick"))
		self.assertEqual(AutoModRuleTransactions().get(OTHER_GUILD, row.id).action, "delete")

	async def test_infractions_and_retention(self) :
		self.add("test_bad")
		empty = await self.call(AutoModCommands.infractions, self.member)
		self.assertIn("nothing about them", empty.response.send_message.await_args.kwargs["view"].pages[0])
		await self.send(text="bad")
		shown = await self.call(AutoModCommands.infractions, self.member)
		self.assertIn("message deleted", shown.response.send_message.await_args.kwargs["view"].pages[0])
		self.assertTrue(shown.response.send_message.await_args.kwargs["ephemeral"])
		self.assertEqual(Infractions.retention_days(GUILD), 365)
		await self.call(AutoModCommands.retention, 90)
		self.assertEqual(Infractions.retention_days(GUILD), 90)

	async def test_what_the_bot_cannot_do_is_said(self) :
		self.guild.me = self.person(BOT, 50, manage_messages=True)
		self.assertIn("Kick", Rules.permission_problem(self.guild, "kick"))
		self.assertIsNone(Rules.permission_problem(self.guild, "delete"))
		self.assertIsNone(Rules.permission_problem(self.guild, "log"))

	async def test_too_many_rules(self) :
		with patch.object(Rules, "MAX_RULES", 1) :
			self.add("test_bad")
			with self.assertRaises(Refused) :
				self.add("test_bad")


if __name__ == "__main__" :
	unittest.main()
