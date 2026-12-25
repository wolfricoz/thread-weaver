"""Tests for the action runner (classes/automation/Actions.py, overhaul item 06-3).

Each action goes through the queue, in the right lane, and a role that isn't safe to hand out is refused when it's
saved and when it runs. Discord and the saved embeds are stubbed.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database

# Importing the queue's permission notices reads the settings.
create_bot_database()

from classes.automation import Actions  # noqa: E402
from classes.automation.Actions import AddRole, Delete, React, Reply  # noqa: E402
from classes.automation.common import Refused  # noqa: E402
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue, describe_task  # noqa: E402

GUILD, AUTHOR, BOT, ROLE, EMBED, EMOJI = 1701, 2, 3, 40, 50, 700000000000000000


def drain() :
	async def go() :
		while not Queue().empty() :
			await Queue().start()

	asyncio.run(go())


def http_error(status, code=0, text="") :
	return discord.HTTPException(MagicMock(status=status), {"code" : code, "message" : text})


class ActionTestCase(unittest.TestCase) :

	def setUp(self) :
		Queue().clear()
		self.addCleanup(Queue().clear)
		self.addCleanup(patch.stopall)
		patch.dict(StaffScopes._cache, {GUILD : ()}).start()  # no staff groups
		patch.dict(ConfigData().data, {str(GUILD) : {}}).start()  # no settings, so no staff mode either
		self.notice = patch.object(Actions.PermissionNotice, "notify", AsyncMock()).start()
		self.log = patch.object(Actions.LogRouter, "post").start()
		self.embed = discord.Embed(title="Saved")
		self.load = patch.object(Actions, "saved_embed",
		                         side_effect=lambda guild, which, context=None : self.embed if which == EMBED else None).start()
		self.mine = discord.Permissions.all()
		self.me = SimpleNamespace(id=BOT, guild_permissions=discord.Permissions(manage_roles=True),
		                          top_role=SimpleNamespace(name="Bot", position=10))
		self.guild = MagicMock(id=GUILD, member_count=5, me=self.me)
		self.guild.name = "Home"
		self.role = self.make_role()
		self.guild.get_role = lambda i : self.role if i == ROLE else None
		self.guild.get_emoji = lambda i : object() if i == EMOJI else None
		self.author = SimpleNamespace(id=AUTHOR, name="@everyone", mention=f"<@{AUTHOR}>", roles=[], add_roles=AsyncMock())
		self.guild.get_member = lambda i : self.author if i == AUTHOR else None
		self.channel = MagicMock(spec=discord.TextChannel, id=9, guild=self.guild)
		self.channel.permissions_for = lambda who : self.mine
		self.channel.send = AsyncMock()
		self.message = MagicMock(spec=discord.Message, id=8, guild=self.guild, author=self.author, channel=self.channel)
		self.message.add_reaction, self.message.delete = AsyncMock(), AsyncMock()

	def make_role(self, position=5, **permissions) :
		role = MagicMock(permissions=discord.Permissions(**permissions), managed=False, guild=self.guild, id=ROLE)
		role.name = "Reader"
		role.is_default.return_value = False
		role.__ge__ = lambda _, top_role : position >= top_role.position
		return role

	def run_actions(self, *actions, context=None) :
		Actions.run(self.message, actions, context)
		drain()

	def sent(self) :
		return self.channel.send.await_args


class TestSaving(ActionTestCase) :

	def refused(self, action) :
		with self.assertRaises(Refused) as refused :
			Actions.check(self.guild, action)
		return str(refused.exception)

	def test_reply(self) :
		for action in (Reply("hi"), Reply(None, EMBED), Reply("x" * 2000, EMBED)) :
			Actions.check(self.guild, action)
		for action in (Reply(), Reply("  "), Reply("x" * 2001), Reply("hi", 51)) :
			self.refused(action)

	def test_react(self) :
		for emoji in ("👍", "❤️", "1️⃣", "👨‍👩‍👧", "🇳🇱", "ℹ️", f"<:ok:{EMOJI}>", f"<a:ok:{EMOJI}>") :
			Actions.check(self.guild, React(emoji))
		for emoji in ("", "ok", "é", "👍 👍", "1", f"<:ok:{EMOJI + 1}>", "😀" * 21) :
			self.refused(React(emoji))

	def test_role(self) :
		Actions.check(self.guild, AddRole(ROLE))
		self.assertIn("doesn't exist", self.refused(AddRole(41)))
		self.role = self.make_role(administrator=True)
		self.assertIn("too powerful", self.refused(AddRole(ROLE)))
		self.role = self.make_role(position=11)
		self.assertIn("highest role", self.refused(AddRole(ROLE)))

	def test_delete(self) :
		Actions.check(self.guild, Delete())


class TestLanes(ActionTestCase) :

	def test_every_action_waits_in_the_right_lane(self) :
		Actions.run(self.message, [Reply("a"), React("👍"), AddRole(ROLE), Delete()])
		self.assertEqual((len(Queue().high_priority_queue), len(Queue().normal_priority_queue)), (1, 3))
		for stub in (self.channel.send, self.message.add_reaction, self.author.add_roles, self.message.delete) :
			stub.assert_not_awaited()
		drain()
		for stub in (self.channel.send, self.message.add_reaction, self.author.add_roles, self.message.delete) :
			stub.assert_awaited_once()

	def test_the_queues_log_gets_no_texts(self) :
		Actions.run(self.message, [Reply("secret text")], {"reason" : "secret value"})
		self.assertNotIn("secret", describe_task(Queue().normal_priority_queue[0], include_args=True))
		drain()

	def test_not_an_action(self) :
		with self.assertRaises(TypeError) :
			Actions.run(self.message, ["delete"])


class TestReply(ActionTestCase) :

	def test_fills_in_placeholders_and_quotes_the_message(self) :
		self.run_actions(Reply("Hi {user} in {server}, {ticket}"), context={"ticket" : 5})
		self.assertEqual(self.sent().args[0], f"Hi <@{AUTHOR}> in Home, 5")
		self.assertIs(self.sent().kwargs["reference"], self.message.to_reference.return_value)

	def test_pings_only_the_author(self) :
		self.run_actions(Reply("@everyone <@&5> <@6> {user_name}"))
		allowed = self.sent().kwargs["allowed_mentions"]
		self.assertEqual((allowed.everyone, allowed.roles, allowed.users, allowed.replied_user),
		                 (False, False, [self.author], False))
		self.assertNotIn("> @everyone", self.sent().args[0], "a name can't mention either")

	def test_embed(self) :
		self.run_actions(Reply(None, EMBED))
		self.assertEqual((self.sent().args[0], self.sent().kwargs["embed"]), (None, self.embed))
		self.assertEqual(self.load.call_args.args[2]["user_id"], AUTHOR)

	def test_a_deleted_embed(self) :
		self.run_actions(Reply(None, 51))
		self.channel.send.assert_not_awaited()
		self.run_actions(Reply("Text", 51))
		self.assertEqual((self.sent().args[0], self.sent().kwargs["embed"]), ("Text", None))

	def test_a_long_value_still_fits(self) :
		self.run_actions(Reply("{x}"), context={"x" : "y" * 5000})
		self.assertEqual(len(self.sent().args[0]), 2000)

	def test_a_message_that_was_deleted_gets_no_answer(self) :
		self.channel.send.side_effect = discord.HTTPException(MagicMock(status=400), {
			"code" : 50035, "message" : "Invalid Form Body",
			"errors" : {"message_reference" : {"_errors" : [{"code" : "MESSAGE_REFERENCE_UNKNOWN_MESSAGE",
			                                                 "message" : "Unknown message"}]}}})
		with self.assertNoLogs(level="ERROR") :
			self.run_actions(Reply("hi"))
		self.channel.send.side_effect = http_error(400, 50035, "Something else")
		with self.assertLogs(level="ERROR") :
			self.run_actions(Reply("hi"))

	def test_with_delete_it_doesnt_quote(self) :
		self.run_actions(Reply("hi"), Delete())
		self.assertIsNone(self.sent().kwargs["reference"])

	def test_missing_permissions_are_reported(self) :
		self.mine = discord.Permissions(view_channel=True, send_messages=True, read_message_history=True)
		self.run_actions(Reply(None, EMBED))
		self.channel.send.assert_not_awaited()
		self.assertEqual(self.notice.await_args.kwargs["missing"], ["embed_links"])
		self.run_actions(Reply("hi"))
		self.channel.send.assert_awaited_once()


class TestOtherActions(ActionTestCase) :

	def test_react(self) :
		self.run_actions(React("👍"))
		self.message.add_reaction.assert_awaited_once_with("👍")

	def test_react_when_the_author_blocked_the_bot(self) :
		self.message.add_reaction.side_effect = http_error(403, 90001, "Reaction blocked")
		with self.assertNoLogs(level="WARNING") :
			self.run_actions(React("👍"))

	def test_add_role(self) :
		self.run_actions(AddRole(ROLE))
		self.assertIs(self.author.add_roles.await_args.args[0], self.role)
		self.log.assert_not_called()

	def test_a_role_that_makes_someone_staff_is_not_given(self) :
		group = StaffScopes.Group(ROLE, StaffScopes.MODERATOR, frozenset(), None)
		self.role = self.make_role(manage_messages=True)
		with self.assertRaisesRegex(Refused, "staff permissions, so it can't be handed out automatically") :
			Actions.check(self.guild, AddRole(ROLE))
		self.role = self.make_role()
		with patch.dict(StaffScopes._cache, {GUILD : (group,)}) :
			with self.assertRaisesRegex(Refused, "staff group") :
				Actions.check(self.guild, AddRole(ROLE))
			self.run_actions(AddRole(ROLE))
		self.author.add_roles.assert_not_awaited()
		self.assertIn("staff group", self.log.call_args.args[2].text)

	def test_a_role_that_became_unsafe_is_not_given(self) :
		Actions.check(self.guild, AddRole(ROLE))
		for role in (self.make_role(ban_members=True), self.make_role(position=11), None) :
			self.role = role
			self.log.reset_mock()
			self.run_actions(AddRole(ROLE))
			self.author.add_roles.assert_not_awaited()
			self.assertIn(f"<@{AUTHOR}>", self.log.call_args.args[2].text)

	def test_a_role_the_member_has_or_a_member_who_left(self) :
		self.author.roles = [self.role]
		self.run_actions(AddRole(ROLE))
		self.author.roles = []
		self.guild.get_member = lambda i : None
		self.run_actions(AddRole(ROLE))
		self.author.add_roles.assert_not_awaited()

	def test_delete(self) :
		self.run_actions(Delete())
		self.message.delete.assert_awaited_once()
		self.mine = discord.Permissions(view_channel=True)
		self.run_actions(Delete())
		self.message.delete.assert_awaited_once()
		self.assertEqual(self.notice.await_args.kwargs["missing"], ["manage_messages"])


if __name__ == "__main__" :
	unittest.main()
