"""Tests for saved embeds (classes/automation/Embeds.py, /embed, api/embeds.py, overhaul item 06-4).

An embed can be built with a live preview, saved, posted and reused, and the same limits hold in Discord and through
the API. Runs against the test database; Discord is stubbed and the queue is drained by hand.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the cogs runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.gdpr.Removal import Registry  # with every source registered
from classes.automation import Embeds, common  # noqa: E402
from classes.automation.Embeds import LIMITS, BadEmbed, Gone, InUse, NameTaken, saved_embed  # noqa: E402
from classes.automation.common import Refused, clean_name  # noqa: E402
from classes.automation.context import member_context  # noqa: E402
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.kernel.StaffScopes import MANAGE_EMBEDS, has_scope  # noqa: E402
from database.transactions.EmbedTransactions import EmbedTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.StaffScopeTransactions import StaffScopeTransactions  # noqa: E402
from modules import Embeds as command_module  # noqa: E402
from modules.Embeds import SavedEmbedCommands  # noqa: E402
from tests.test_modules import api_helpers as helpers  # noqa: E402
from views.automation import EmbedBuilder as builder_module  # noqa: E402
from views.automation.EmbedBuilder import EmbedBuilder  # noqa: E402

GUILD, OTHER_GUILD, USER, CHANNEL = 1601, 1602, 2, 50
FULL = {
	"title"     : "Welcome to {server}", "description" : "Hi {user}", "color" : 0x5865F2,
	"author"    : {"name" : "{user_name}"}, "footer" : {"text" : "{member_count} members"},
	"image"     : {"url" : "https://example.com/a.png"}, "thumbnail" : {"url" : "https://example.com/b.png?x=1"},
	"fields"    : [{"name" : "Rules", "value" : "Be nice", "inline" : True},
	               {"name" : "ID", "value" : "{user_id}", "inline" : False}],
}
# What a dashboard or a form could send, and a word from the answer.
REFUSED = [
	({}, "at least"), ({"color" : 5}, "at least"), ({"title" : "  "}, "at least"), ([], "isn't an embed"),
	({"title" : "x" * 257}, "256"), ({"description" : "x" * 4001}, "4000"), ({"author" : {"name" : "x" * 257}}, "256"),
	({"footer" : {"text" : "x" * 2049}}, "2048"), ({"title" : 5}, "must be text"), ({"title" : "\ud800"}, "can't be used"),
	({"title" : "a", "url" : "https://example.com"}, "Unknown parts: url"),
	({"title" : "a", "color" : "blurple"}, "colour"), ({"title" : "a", "color" : 0x1000000}, "colour"),
	({"title" : "a", "color" : True}, "colour"), ({"title" : "a", "color" : -1}, "colour"),
	({"image" : {"url" : "http://example.com/a.png"}}, "https://"), ({"image" : {"url" : "javascript:alert(1)"}}, "https://"),
	({"thumbnail" : {"url" : "https://"}}, "https://"), ({"thumbnail" : {"url" : "https://exa mple.com"}}, "https://"),
	({"image" : {"url" : "https://example.com:port/"}}, "https://"), ({"image" : {"url" : "https://[bad"}}, "https://"),
	({"image" : {"url" : "attachment://a.png"}}, "https://"), ({"image" : "https://example.com/a.png"}, "only have"),
	({"image" : {"url" : f"https://example.com/{'x' * 2048}"}}, "2048"),
	({"author" : {"name" : "a", "icon_url" : "https://example.com"}}, "only have"),
	({"fields" : [{"name" : "a", "value" : "b"}] * 26}, "at most 25"), ({"fields" : {"name" : "a"}}, "list"),
	({"fields" : [{"name" : "a", "value" : " "}]}, "Field 1 needs"), ({"fields" : ["a"]}, "Field 1 can only"),
	({"fields" : [{"name" : "a" * 257, "value" : "b"}]}, "256"), ({"fields" : [{"name" : "a", "value" : "b" * 1025}]}, "1024"),
	({"fields" : [{"name" : "a", "value" : "b", "inline" : "yes"}]}, "true or false"),
	({"description" : "x" * 4000, "footer" : {"text" : "x" * 2001}}, "6000"),
]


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


class TestCheck(unittest.TestCase) :

	def test_a_full_embed_is_kept_as_it_is(self) :
		self.assertEqual(Embeds.check(FULL), FULL)

	def test_everything_at_its_limit_is_accepted(self) :
		Embeds.check({"title" : "x" * 256, "description" : "x" * 4000, "author" : {"name" : "x" * 256}})
		Embeds.check({"fields" : [{"name" : "a", "value" : "b"}] * 25})
		Embeds.check({"description" : "x" * 4000, "footer" : {"text" : "x" * 2000}})

	def test_empty_parts_are_left_out_and_colours_can_be_typed(self) :
		self.assertEqual(Embeds.check({"title" : " a ", "description" : "", "color" : "#5865f2", "footer" : {"text" : ""},
		                               "image" : None, "fields" : []}), {"title" : "a", "color" : 0x5865F2})
		self.assertEqual(Embeds.check({"title" : "a", "color" : 0})["color"], 0)

	def test_refused(self) :
		for data, word in REFUSED :
			with self.subTest(str(data)[:80]), self.assertRaises(BadEmbed) as refused :
				Embeds.check(data)
			self.assertIn(word, str(refused.exception))

	def test_every_problem_at_once(self) :
		with self.assertRaises(BadEmbed) as refused :
			Embeds.check({"title" : "x" * 257, "color" : "red", "image" : {"url" : "x"}})
		self.assertEqual(len(refused.exception.problems), 3)

	def test_names(self) :
		self.assertEqual(clean_name("  Server   RULES "), "server rules")
		self.assertEqual(clean_name("👨‍👩‍👧 family"), "👨‍👩‍👧 family")
		for name in ("", "  ", "x" * 51, "a`b", "a\x00b", "\ud800") :
			with self.subTest(repr(name)), self.assertRaises(Refused) :
				clean_name(name)

	def test_the_choices_fit_discord(self) :
		names = [f"embed {number}" for number in range(40)]
		self.assertEqual(len(common.name_choices(names, "")), 25)
		self.assertEqual([c.value for c in common.name_choices(names, " Embed 39")], ["embed 39"])

	def test_pages(self) :
		pages = common.pages(["x" * 900] * 5)
		self.assertEqual(len(pages), 3)
		self.assertTrue(all(0 < len(page) <= 1900 for page in pages))


class TestBuild(unittest.TestCase) :

	def test_placeholders_are_filled_in_everywhere(self) :
		member = SimpleNamespace(id=USER, name="ann", mention=f"<@{USER}>")
		embed = Embeds.build(FULL, member_context(member, SimpleNamespace(name="Home", member_count=7)))
		self.assertEqual((embed.title, embed.description, embed.author.name, embed.footer.text),
		                 ("Welcome to Home", f"Hi <@{USER}>", "ann", "7 members"))
		self.assertEqual([(f.name, f.value, f.inline) for f in embed.fields], [("Rules", "Be nice", True), ("ID", "2", False)])
		self.assertEqual((embed.colour.value, embed.image.url), (0x5865F2, "https://example.com/a.png"))

	def test_without_values_the_placeholders_stay(self) :
		self.assertEqual(Embeds.build(FULL).title, "Welcome to {server}")

	def test_long_values_are_cut_to_the_limits(self) :
		data = Embeds.check({"title" : "{x}", "description" : "{x}", "author" : {"name" : "{x}"}, "footer" : {"text" : "{x}"},
		                     "fields" : [{"name" : "{x}", "value" : "{x}"}] * 25})
		embed = Embeds.build(data, {"x" : "y" * 5000})
		self.assertLessEqual(len(embed), LIMITS["total"])
		self.assertLessEqual(len(embed.title), 256)
		self.assertTrue(all(f.name and f.value and len(f.name) <= 256 and len(f.value) <= 1024 for f in embed.fields))

	def test_an_empty_value_leaves_no_empty_field(self) :
		embed = Embeds.build({"fields" : [{"name" : "{x}", "value" : "{x}", "inline" : False}]}, {"x" : ""})
		self.assertEqual((embed.fields[0].name, embed.fields[0].value), ("\u200b", "\u200b"))


class EmbedTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		StaffScopes.clear_cache()
		Queue().clear()
		self.addCleanup(drop_bot_database)
		self.addCleanup(clear_queue)
		self.addCleanup(patch.stopall)
		patch.dict(Embeds._uses, clear=True).start()
		self.changes = []
		patch.object(common.ConfigUtils, "log_change", side_effect=self.log).start()
		self.guild = SimpleNamespace(id=GUILD, name="Home", member_count=7, owner_id=1, me=None)
		self.user = SimpleNamespace(id=USER, name="ann", mention=f"<@{USER}>", guild=self.guild, roles=[],
		                            guild_permissions=discord.Permissions(manage_guild=True))
		self.channel = self.make_channel()
		self.cog = SavedEmbedCommands(None)

	async def log(self, guild, changes, user_name=None) :
		self.changes.append(changes)

	def make_channel(self, mine=discord.Permissions.all(), theirs=discord.Permissions.all()) :
		channel = MagicMock(spec=discord.TextChannel, id=CHANNEL, mention=f"<#{CHANNEL}>", category_id=None)
		channel.guild = self.guild
		channel.permissions_for = lambda who : theirs if who is self.user else mine
		channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/x"))
		return channel

	def interaction(self) :
		inter = MagicMock(guild=self.guild, guild_id=GUILD, user=self.user, channel=self.channel)
		for name in ("send_message", "edit_message", "send_modal", "defer") :
			setattr(inter.response, name, AsyncMock())
		inter.followup.send = AsyncMock()
		return inter

	def call(self, name, *args) :
		"""Runs a command and returns the interaction. Every answer has to be private."""
		inter = self.interaction()

		async def go() :
			await getattr(SavedEmbedCommands, name).callback(self.cog, inter, *args)

		run(go())
		drain()
		for sent in inter.response.send_message.call_args_list + inter.followup.send.call_args_list :
			self.assertTrue(sent.kwargs["ephemeral"])
		return inter

	def said(self, inter) :
		calls = inter.response.send_message.call_args_list + inter.followup.send.call_args_list
		return "\n".join(call.args[0] for call in calls if call.args)

	def save(self, name="rules", data=None, guild_id=GUILD) :
		return Embeds.create(guild_id, name, data or FULL, USER)


class TestStorage(EmbedTestCase) :

	def test_save_and_reuse_by_name_and_id(self) :
		row = self.save("Rules")
		for which in ("rules", " RULES ", row.id) :
			embed = saved_embed(GUILD, which, {"server" : "Home"})
			self.assertEqual(embed.title, "Welcome to Home")
		self.assertIsNone(saved_embed(GUILD, "nope"))
		self.assertIsNone(saved_embed(GUILD, "a`b"))

	def test_another_servers_embed_does_not_exist(self) :
		row = self.save(guild_id=OTHER_GUILD)
		self.assertIsNone(saved_embed(GUILD, row.id))
		self.assertIsNone(saved_embed(GUILD, "rules"))
		for change in (lambda : Embeds.change(GUILD, row.id, FULL), lambda : Embeds.delete(GUILD, row.id)) :
			with self.assertRaises(Gone) :
				change()
		self.save()  # the same name is free here

	def test_a_name_is_used_once(self) :
		self.save()
		with self.assertRaises(NameTaken) :
			self.save("RULES")

	def test_change(self) :
		row = self.save()
		Embeds.change(GUILD, row.id, {"title" : "New"})
		self.assertEqual(saved_embed(GUILD, "rules").title, "New")
		with self.assertRaises(BadEmbed) :
			Embeds.change(GUILD, row.id, {"title" : ""})
		self.assertEqual(saved_embed(GUILD, "rules").title, "New")

	def test_an_embed_in_use_cannot_be_deleted(self) :
		row = self.save()
		Embeds.register_use("tags", lambda guild_id, embed_id : ["faq"] if embed_id == row.id else [])
		with self.assertRaisesRegex(InUse, "tags: `faq`") :
			Embeds.delete(GUILD, row.id)
		Embeds.register_use("tags", lambda guild_id, embed_id : [])
		Embeds.delete(GUILD, row.id)
		self.assertIsNone(saved_embed(GUILD, "rules"))

	def test_a_failed_write_is_not_reported_as_saved(self) :
		with patch.object(EmbedTransactions, "commit", lambda self, session : session.rollback()) :
			with self.assertRaisesRegex(Refused, "couldn't be saved") :
				self.save()

	def test_forgetting_a_member_keeps_the_embed(self) :
		self.save()
		self.assertEqual(Registry.erase(USER), [])
		self.assertIsNone(EmbedTransactions().by_name(GUILD, "rules").created_by)

	def test_goes_with_the_server(self) :
		self.save()
		ServerTransactions().delete_permanent(GUILD)
		self.assertEqual(EmbedTransactions().for_server(GUILD), [])


class TestCommands(EmbedTestCase) :

	def test_only_staff_with_the_scope(self) :
		for command in self.cog.walk_app_commands() :
			self.assertEqual(len(command.checks), 1, command.name)
			self.assertTrue(command.checks[0](self.interaction()))
			member = SimpleNamespace(**{**vars(self.user), "guild_permissions" : discord.Permissions(manage_messages=True)})
			self.assertFalse(command.checks[0](MagicMock(guild=self.guild, user=member, channel=self.channel)))
		self.assertTrue(has_scope(self.user, MANAGE_EMBEDS))

	def test_post_fills_in_the_embed_and_pings_nobody_else(self) :
		self.save()
		inter = self.call("post", "rules")
		sent = self.channel.send.await_args.kwargs
		self.assertEqual(sent["embed"].title, "Welcome to Home")
		self.assertEqual((sent["allowed_mentions"].everyone, sent["allowed_mentions"].roles), (False, False))
		self.assertIn("Posted", self.said(inter))

	def test_post_where_the_member_or_the_bot_may_not(self) :
		self.save()
		here = self.channel
		for channel in (self.make_channel(theirs=discord.Permissions(view_channel=True)),
		                self.make_channel(mine=discord.Permissions(view_channel=True, send_messages=True))) :
			self.call("post", "rules", channel)
			channel.send.assert_not_awaited()
		here.send.assert_not_awaited()

	def test_post_outside_the_staff_groups_channels(self) :
		self.save()
		with patch.object(command_module, "has_scope", return_value=False) as asked :
			self.assertIn("can't post", self.said(self.call("post", "rules")))
		asked.assert_called_once_with(self.user, MANAGE_EMBEDS, self.channel)

	def test_post_that_discord_refuses(self) :
		self.save()
		self.channel.send.side_effect = discord.HTTPException(MagicMock(status=400), "bad link")
		self.assertIn("didn't accept", self.said(self.call("post", "rules")))

	def test_preview_and_unknown_name(self) :
		self.save()
		shown = self.call("preview", "rules").response.send_message.await_args.kwargs["embed"]
		self.assertEqual(shown.author.name, "ann")
		for name in ("preview", "edit", "post", "delete") :
			self.assertIn("no saved embed", self.said(self.call(name, "nope")))

	def test_list(self) :
		self.assertIn("no saved embeds", self.said(self.call("list_embeds")))
		self.save()
		Embeds.register_use("tags", lambda guild_id, embed_id : ["faq"])
		self.assertRegex(self.said(self.call("list_embeds")), "`rules`.*tags: `faq`")

	def test_delete_asks_first(self) :
		self.save()
		with patch.object(command_module.ConfirmButtons, "send_confirmation", AsyncMock(return_value=False)) :
			self.call("delete", "rules")
		self.assertIsNotNone(saved_embed(GUILD, "rules"))
		with patch.object(command_module.ConfirmButtons, "send_confirmation", AsyncMock(return_value=True)) :
			self.call("delete", "rules")
		self.assertIsNone(saved_embed(GUILD, "rules"))
		self.assertEqual(self.changes, [{"embed rules" : None}])

	def test_delete_while_in_use(self) :
		self.save()
		Embeds.register_use("tags", lambda guild_id, embed_id : ["faq"])
		with patch.object(command_module.ConfirmButtons, "send_confirmation", AsyncMock()) as asked :
			self.assertIn("still used", self.said(self.call("delete", "rules")))
		asked.assert_not_awaited()

	def test_create_refuses_a_taken_or_bad_name(self) :
		self.save()
		self.assertIn("already", self.said(self.call("create", "Rules")))
		self.assertIn("backtick", self.said(self.call("create", "a`b")))


class TestBuilder(EmbedTestCase) :

	def open(self, command="create", name="rules") :
		return self.call(command, name).response.send_message.await_args.kwargs["view"]

	def press(self, view, item, **typed) :
		"""Presses a button, fills in the form it opens, and returns the interaction of the form."""

		async def go() :
			opened = self.interaction()
			await item.callback(opened)
			if not typed :
				return opened
			modal = opened.response.send_modal.await_args.args[0]
			for part, value in typed.items() :
				component = modal.inputs[part].component
				if isinstance(component, discord.ui.Select) :
					component._values = [value]
				else :
					component._value = value
			sent = self.interaction()
			await modal.on_submit(sent)
			return sent

		return run(go())

	def test_build_preview_and_save(self) :
		view = self.open()
		self.assertTrue(view.save_button.disabled)
		shown = self.press(view, view.texts, title="Hi {user_name}", description="Text", color="#5865F2", author="",
		                   footer="").response.edit_message.await_args.kwargs
		self.assertEqual((shown["embed"].title, shown["embed"].colour.value), ("Hi ann", 0x5865F2))
		self.assertFalse(view.save_button.disabled)
		self.press(view, view.images, image="https://example.com/a.png", thumbnail="")
		shown = self.press(view, view.add_field, name="A", value="B", inline="yes").response.edit_message.await_args.kwargs
		self.assertEqual((shown["embed"].image.url, len(shown["embed"].fields)), ("https://example.com/a.png", 1))
		self.assertEqual(EmbedTransactions().names(GUILD), [], "nothing is stored before Save")
		self.press(view, view.save_button)
		self.assertEqual(EmbedTransactions().by_name(GUILD, "rules").data, {
			"title"  : "Hi {user_name}", "description" : "Text", "color" : 0x5865F2,
			"image"  : {"url" : "https://example.com/a.png"}, "fields" : [{"name" : "A", "value" : "B", "inline" : True}]})
		drain()
		self.assertEqual(self.changes, [{"embed rules" : "added"}])

	def test_a_mistake_keeps_the_text_and_the_last_preview(self) :
		view = self.open()
		self.press(view, view.images, image="https://example.com/a.png", thumbnail="")
		shown = self.press(view, view.images, image="http://example.com/b.png", thumbnail="").response.edit_message
		self.assertIn("https://", shown.await_args.kwargs["content"])
		self.assertEqual(shown.await_args.kwargs["embed"].image.url, "https://example.com/a.png")
		self.assertTrue(view.save_button.disabled)
		form = self.press(view, view.images).response.send_modal.await_args.args[0]
		self.assertEqual(form.inputs["image"].component.default, "http://example.com/b.png")

	def test_fields_can_be_changed_and_removed(self) :
		self.save()
		view = self.open("edit")
		self.assertEqual(len(view.pick_field.options), 2)
		with patch.object(type(view.pick_field), "values", ["0"]) :
			self.press(view, view.pick_field, name="New", value="Text", inline="no")
			self.assertEqual(view.draft["fields"][0], {"name" : "New", "value" : "Text", "inline" : False})
			self.press(view, view.pick_field, name="", value="", inline="no")
		self.assertEqual([f["name"] for f in view.draft["fields"]], ["ID"])
		self.press(view, view.save_button)
		self.assertEqual([f["name"] for f in EmbedTransactions().by_name(GUILD, "rules").data["fields"]], ["ID"])

	def test_the_25th_field_is_the_last(self) :
		self.save(data={"fields" : [{"name" : "a", "value" : "b"}] * 25})
		view = self.open("edit")
		self.assertTrue(view.add_field.disabled)
		self.assertEqual(len(view.pick_field.options), 25)

	def test_a_link_discord_refuses(self) :
		view = self.open()
		answers = [discord.HTTPException(MagicMock(status=400), "no"), None]
		view.draft = {"image" : {"url" : "https://example.com/a.png"}}
		inter = self.interaction()
		inter.response.edit_message.side_effect = answers
		run(view._show(inter))
		self.assertIn("doesn't accept", inter.response.edit_message.await_args.kwargs["content"])
		self.assertTrue(view.save_button.disabled)

	def test_a_name_taken_in_the_meantime(self) :
		view = self.open()
		self.press(view, view.images, image="https://example.com/a.png", thumbnail="")
		self.save()
		shown = self.press(view, view.save_button).response.edit_message.await_args.kwargs
		self.assertIn("already", shown["content"])
		self.assertFalse(view.is_finished())

	def test_every_form_fits_discord_with_the_longest_texts(self) :
		view = self.open()
		view.draft = {"title" : "x" * 256, "description" : "x" * 4000, "color" : 5, "footer" : {"text" : "x" * 2048},
		              "fields" : [{"name" : "x" * 256, "value" : "x" * 1024, "inline" : True}]}
		view._update()
		self.assertLessEqual(len(view.text()), 2000)
		self.assertLessEqual(max(len(option.label) for option in view.pick_field.options), 100)
		for item in (view.texts, view.images, view.add_field) :
			form = self.press(view, item).response.send_modal.await_args.args[0]
			self.assertLessEqual(len(form.children), 5)
			for label in form.inputs.values() :
				self.assertLessEqual(len(label.text), 45)
				if isinstance(label.component, discord.ui.TextInput) :
					self.assertLessEqual(label.component.max_length, 4000)
					self.assertLessEqual(len(label.component.default or ""), label.component.max_length)

	def test_only_the_builder_while_still_allowed(self) :
		async def allowed(view, user) :
			inter = self.interaction()
			inter.user = user
			return await view.interaction_check(inter)

		view = self.open()
		self.assertIsInstance(view, EmbedBuilder)
		self.assertTrue(run(allowed(view, self.user)))
		self.assertFalse(run(allowed(view, SimpleNamespace(id=99))))
		with patch.object(builder_module, "has_scope", return_value=False) :
			self.assertFalse(run(allowed(view, self.user)))


class TestApi(helpers.SetupApiTests, helpers.SetupApiTestCase) :

	PATH = f"/embeds/{helpers.GUILD}"
	ROUTERS = ("embeds_router",)
	CALLS = [("GET", PATH, None), ("POST", PATH, {"name" : "a", "embed" : FULL}),
	         ("PUT", f"{PATH}/1", FULL), ("DELETE", f"{PATH}/1", None)]
	FOREIGN = [("PUT", f"{PATH}/1", FULL), ("DELETE", f"{PATH}/1", None)]

	def setUp(self) :
		super().setUp()
		uses = patch.dict(Embeds._uses, clear=True)
		uses.start()
		self.addCleanup(uses.stop)

	def make_foreign(self) :
		Embeds.create(helpers.OTHER, "theirs", FULL, created_by=None)

	def foreign_state(self) :
		return self.ok("GET", f"/embeds/{helpers.OTHER}")["embeds"]

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_who_may(self) :
		"""The staff scope of /embed, not just any member; and the log has who it was."""
		StaffScopeTransactions().set_role(helpers.GUILD, helpers.ROLE, "senior", commands="embeds.manage", channels=None)
		StaffScopes.clear_cache()
		with patch("api.embeds.log") as log :
			made = self.ok("POST", self.PATH, {"name" : "rules", "embed" : FULL}, user=helpers.MEMBER)
		self.assertEqual(log.call_args.args[0].id, helpers.MEMBER)
		self.assertEqual(EmbedTransactions().get(helpers.GUILD, int(made["id"])).created_by, helpers.MEMBER)
		self.refused("GET", self.PATH, user=helpers.STAFF, status=403, says="isn't allowed")

	def test_create_list_change_delete(self) :
		made = self.ok("POST", self.PATH, {"name" : "Rules", "embed" : FULL})
		self.assertEqual((made["name"], made["embed"]), ("rules", FULL))
		listed = self.ok("GET", self.PATH)
		self.assertEqual((listed["embeds"], listed["limits"]["fields"]), ([made], 25))
		self.assertIn("user", listed["placeholders"])
		self.assertEqual(self.ok("PUT", f"{self.PATH}/{made['id']}", {"title" : "New"})["embed"], {"title" : "New"})
		self.ok("DELETE", f"{self.PATH}/{made['id']}")
		self.assertEqual(self.ok("GET", self.PATH)["embeds"], [])
		self.assertEqual(len(Queue().low_priority_queue), 3, "every change goes to the change log")

	def test_the_same_limits_as_in_discord(self) :
		made = self.ok("POST", self.PATH, {"name" : "rules", "embed" : FULL})
		for embed, word in REFUSED :
			if not isinstance(embed, dict) :
				continue  # FastAPI refuses this before the validator does
			with self.subTest(str(embed)[:80]) :
				self.refused("POST", self.PATH, {"name" : "new", "embed" : embed}, says=word)
				self.refused("PUT", f"{self.PATH}/{made['id']}", embed, says=word)
		self.assertEqual([row.data for row in EmbedTransactions().for_server(helpers.GUILD)], [FULL])

	def test_refusals(self) :
		made = self.ok("POST", self.PATH, {"name" : "rules", "embed" : FULL})
		self.refused("POST", self.PATH, {"name" : "Rules", "embed" : FULL}, status=409)
		self.refused("POST", self.PATH, {"name" : "a`b", "embed" : FULL})
		self.refused("GET", "/embeds/999", status=404)
		for number in ("999999", "99999999999999999999999") :
			self.refused("PUT", f"{self.PATH}/{number}", FULL, status=404)
			self.refused("DELETE", f"{self.PATH}/{number}", status=404)
		Embeds.register_use("tags", lambda guild_id, embed_id : ["faq"])
		self.refused("DELETE", f"{self.PATH}/{made['id']}", status=409, says="faq")


if __name__ == "__main__" :
	unittest.main()
