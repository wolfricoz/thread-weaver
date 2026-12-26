"""Tests for tags (modules/Tags.py, overhaul item 06-6).

Autocomplete lists the server's tags, /tag posts a text or an embed, and only staff with the scope can change them.
Runs against the test database; Discord is stubbed.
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
from classes.automation.common import Refused  # noqa: E402
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.TagTransactions import TagTransactions  # noqa: E402
from modules import Tags  # noqa: E402
from modules.Tags import TagCommands  # noqa: E402

GUILD, OTHER_GUILD, USER = 1901, 1902, 2


def run(coro) :
	return asyncio.run(coro)


class TagTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		StaffScopes.clear_cache()
		self.addCleanup(drop_bot_database)
		self.addCleanup(Queue().clear)
		self.addCleanup(patch.stopall)
		self.logged = patch.object(common.ConfigUtils, "log_change", MagicMock(return_value=None)).start()
		self.guild = MagicMock(id=GUILD, member_count=7, owner_id=1)
		self.guild.name = "Home"
		self.user = SimpleNamespace(id=USER, name="ann", mention=f"<@{USER}>", guild=self.guild, roles=[],
		                            guild_permissions=discord.Permissions(manage_messages=True))
		self.rows = TagTransactions()
		self.cog = TagCommands(None)

	def interaction(self) :
		channel = MagicMock(spec=discord.TextChannel, id=50)
		channel.permissions_for = lambda who : who.guild_permissions
		inter = MagicMock(guild=self.guild, guild_id=GUILD, user=self.user, channel=channel)
		inter.response.send_message, inter.response.send_modal = AsyncMock(), AsyncMock()
		inter.followup.send = AsyncMock()
		return inter

	def call(self, name, *args) :
		inter = self.interaction()

		async def go() :
			await getattr(TagCommands, name).callback(self.cog, inter, *args)

		run(go())
		return inter.response

	def submit(self, response, text="", embed="") :
		"""Fills in the form a command opened."""
		inter = self.interaction()

		async def go() :
			modal = response.send_modal.await_args.args[0]
			modal.text._value, modal.embed._value = text, embed
			await modal.on_submit(inter)

		run(go())
		return inter.response

	def private(self, response) -> str :
		self.assertTrue(response.send_message.await_args.kwargs["ephemeral"])
		return response.send_message.await_args.args[0]

	def embed(self) :
		return Embeds.create(GUILD, "welcome", {"title" : "Hi {user_name}"}, USER)


class TestTag(TagTestCase) :

	def test_posts_the_text_and_pings_only_who_used_it(self) :
		self.rows.add(GUILD, "rules", "{user}, see {server}. @everyone <@&5>", None, USER)
		sent = self.call("tag", " RULES").send_message.await_args
		self.assertEqual(sent.args[0], f"<@{USER}>, see Home. @everyone <@&5>")
		self.assertNotIn("ephemeral", sent.kwargs)
		allowed = sent.kwargs["allowed_mentions"]
		self.assertEqual((allowed.everyone, allowed.roles, allowed.users), (False, False, [self.user]))

	def test_posts_an_embed(self) :
		self.rows.add(GUILD, "welcome", None, self.embed().id, USER)
		sent = self.call("tag", "welcome").send_message.await_args
		self.assertEqual((sent.args[0], sent.kwargs["embed"].title), (None, "Hi ann"))

	def test_an_embed_that_is_gone(self) :
		self.rows.add(GUILD, "empty", None, None, USER)
		self.assertIn("empty", self.private(self.call("tag", "empty")))

	def test_unknown_or_another_servers_tag(self) :
		self.rows.add(OTHER_GUILD, "rules", "x", None, USER)
		for name in ("rules", "a`b", "") :
			self.assertIn("no tag", self.private(self.call("tag", name)))

	def test_autocomplete_lists_this_servers_tags(self) :
		for name in ("rules", "faq", "roles") :
			self.rows.add(GUILD, name, "x", None, USER)
		self.rows.add(OTHER_GUILD, "secret", "x", None, USER)
		self.assertEqual([c.value for c in run(Tags._names(self.interaction(), ""))], ["faq", "roles", "rules"])
		self.assertEqual([c.value for c in run(Tags._names(self.interaction(), "RUL"))], ["rules"])


class TestManaging(TagTestCase) :

	def test_only_staff_with_the_scope_can_change_them(self) :
		self.assertEqual(TagCommands.tag.checks, [], "everyone can use /tag")
		self.assertEqual({c.name for c in TagCommands.tags.commands}, {"create", "edit", "delete", "list"})
		for command in TagCommands.tags.commands :
			check, = command.checks
			self.assertTrue(check(self.interaction()), command.name)
			with patch.object(self.user, "guild_permissions", discord.Permissions(send_messages=True)) :
				self.assertFalse(check(self.interaction()), command.name)

	def test_create(self) :
		self.embed()
		self.assertIn("/tag rules", self.private(self.submit(self.call("create", "Rules"), "Be nice", "welcome")))
		row = self.rows.by_name(GUILD, "rules")
		self.assertEqual((row.text, row.created_by), ("Be nice", USER))
		self.assertIsNotNone(row.embed_id)
		self.assertEqual(self.logged.call_args.args[1], {"tag rules" : "added"}, "no text in the log")

	def test_create_refuses(self) :
		self.assertIn("backtick", self.private(self.call("create", "a`b")))
		for text, embed, word in (("", "", "Fill in"), ("x", "nope", "no saved embed")) :
			self.assertIn(word, self.private(self.submit(self.call("create", "rules"), text, embed)))
		opened = self.call("create", "rules")
		self.rows.add(GUILD, "rules", "x", None, USER)
		self.assertIn("already", self.private(self.submit(opened, "y")))
		self.assertIn("already", self.private(self.call("create", "Rules")))
		self.assertEqual(self.rows.by_name(GUILD, "rules").text, "x")

	def test_edit(self) :
		self.rows.add(GUILD, "rules", "Old", self.embed().id, USER)
		opened = self.call("edit", "rules")
		form = opened.send_modal.await_args.args[0]
		self.assertEqual((form.text.default, form.embed.default), ("Old", "welcome"))
		self.submit(opened, "New")
		row = self.rows.by_name(GUILD, "rules")
		self.assertEqual((row.text, row.embed_id), ("New", None))
		self.rows.remove(GUILD, "rules")
		self.assertIn("deleted", self.private(self.submit(opened, "Newer")))

	def test_delete_and_list(self) :
		self.assertIn("no tags", self.private(self.call("list_tags")))
		self.rows.add(GUILD, "rules", "x", None, USER)
		self.assertIn("`rules`", self.private(self.call("list_tags")))
		self.call("delete", "rules")
		self.assertEqual(self.rows.names(GUILD), [])
		self.assertIn("no tag", self.private(self.call("delete", "rules")))

	def test_an_embed_in_a_tag_cannot_be_deleted(self) :
		embed = self.embed()
		self.rows.add(GUILD, "hi", None, embed.id, USER)
		with self.assertRaisesRegex(Refused, "tags: `hi`") :
			Embeds.delete(GUILD, embed.id)

	def test_forgetting_a_member_keeps_the_tag(self) :
		self.rows.add(GUILD, "rules", "x", None, USER)
		self.assertEqual(Registry.erase(USER), [])
		self.assertIsNone(self.rows.by_name(GUILD, "rules").created_by)

	def test_goes_with_the_server(self) :
		self.rows.add(GUILD, "rules", "x", self.embed().id, USER)
		ServerTransactions().delete_permanent(GUILD)
		self.assertEqual(self.rows.names(GUILD), [])


if __name__ == "__main__" :
	unittest.main()
