"""Tests for the permission notice (classes/support/PermissionNotice.py, overhaul item 01-11).

A write Discord refuses produces one clear notice naming the permission and the channel, sent where staff can
act on it, at most once an hour for the same problem. Discord is stubbed with mocks.
"""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.support import PermissionNotice as notice_module
from classes.support.PermissionNotice import PermissionNotice
from project.data import BOT_NAME


def run(coro) :
	return asyncio.run(coro)


def make_channel(name, cls=discord.TextChannel, channel_id=10) :
	channel = MagicMock(spec=cls)
	channel.name = name
	channel.id = channel_id
	channel.send = AsyncMock()
	return channel


def make_guild(owner=None) :
	guild = MagicMock(spec=discord.Guild)
	guild.id = 1
	guild.name = "Cosy Forums"
	guild.me = None
	guild.icon = None
	guild.self_role = None
	guild.owner = owner
	guild.get_channel_or_thread.return_value = None
	return guild


class NoticeTestCase(unittest.TestCase) :

	def setUp(self) :
		PermissionNotice._last_sent = {}
		# By default every target can show embeds and nothing is configured.
		self.missing_in = {}
		self.perms = patch.object(notice_module, "check_missing_channel_permissions",
		                          side_effect=lambda target, perms : [p for p in perms if p in self.missing_in.get(id(target), [])])
		self.perms.start()
		self.mod = patch.object(PermissionNotice, "_mod_channel_id", return_value=0)
		self.mod.start()
		self.accessible = patch.object(notice_module, "find_first_accessible_text_channel", return_value=None)
		self.find_accessible = self.accessible.start()

	def tearDown(self) :
		self.accessible.stop()
		self.mod.stop()
		self.perms.stop()


class TestWording(NoticeTestCase) :

	def test_names_server_channel_permission_and_reason(self) :
		embed = PermissionNotice.build_embed(make_guild(), channel=make_channel("rules-forum"),
		                                     missing=["manage_threads"], purpose="remove a post")
		text = "\n".join([embed.title, embed.description] + [f.value for f in embed.fields])
		self.assertIn(BOT_NAME, embed.title)
		self.assertIn("channel **#rules-forum** in **Cosy Forums**", embed.description)
		self.assertIn("needed so I can remove a post", embed.description)
		self.assertIn("**Manage Threads** — to lock, archive, remove and restore forum posts", text)
		self.assertNotIn("AgeVerifier", text)

	def test_threads_need_send_messages_in_threads(self) :
		thread = make_channel("a post", cls=discord.Thread)
		self.assertIn("send_messages_in_threads", notice_module.default_channel_perms(thread))
		self.assertIn("send_messages", notice_module.default_channel_perms(make_channel("logs")))


class TestDelivery(NoticeTestCase) :

	def test_goes_to_the_mod_channel_not_the_broken_one(self) :
		broken, mod = make_channel("forum", channel_id=10), make_channel("automod-log", channel_id=20)
		guild = make_guild()
		guild.get_channel_or_thread.return_value = mod
		self.assertTrue(run(PermissionNotice.notify(guild, channel=broken, missing=["manage_threads"])))
		mod.send.assert_awaited_once()
		self.assertIsInstance(mod.send.await_args.kwargs["embed"], discord.Embed)
		broken.send.assert_not_awaited()

	def test_plain_text_where_embeds_cant_show(self) :
		broken, fallback = make_channel("forum", channel_id=10), make_channel("general", channel_id=30)
		self.missing_in[id(fallback)] = ["embed_links"]
		self.find_accessible.return_value = fallback
		run(PermissionNotice.notify(make_guild(), channel=broken, missing=["send_messages"]))
		content = fallback.send.await_args.kwargs["content"]
		self.assertIn(f"**{BOT_NAME} is missing permissions in #forum in Cosy Forums**", content)
		self.assertIn("Missing: Send Messages", content)

	def test_falls_back_to_the_owner(self) :
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock()
		run(PermissionNotice.notify(make_guild(owner=owner), channel=make_channel("forum"), missing=["view_channel"]))
		owner.send.assert_awaited_once()

	def test_works_out_missing_permissions_for_a_channel(self) :
		broken = make_channel("logs")
		self.missing_in[id(broken)] = ["embed_links"]
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock()
		run(PermissionNotice.notify(make_guild(owner=owner), channel=broken))
		embed = owner.send.await_args.kwargs["embed"]
		self.assertIn("Embed Links", embed.fields[0].value)

	def test_nothing_missing_sends_nothing(self) :
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock()
		self.assertFalse(run(PermissionNotice.notify(make_guild(owner=owner), channel=make_channel("logs"))))
		owner.send.assert_not_awaited()

	def test_never_raises(self) :
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock(side_effect=RuntimeError("gateway down"))
		with self.assertLogs(level="ERROR") :
			self.assertFalse(run(PermissionNotice.notify(make_guild(owner=owner), missing=["view_channel"])))


class TestThrottle(NoticeTestCase) :

	def test_same_problem_once_an_hour(self) :
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock()
		guild, channel = make_guild(owner=owner), make_channel("forum")
		self.assertTrue(run(PermissionNotice.notify(guild, channel=channel, missing=["manage_threads"])))
		self.assertFalse(run(PermissionNotice.notify(guild, channel=channel, missing=["manage_threads"])))
		self.assertTrue(run(PermissionNotice.notify(guild, channel=channel, missing=["manage_messages"])),
		                "a different problem is reported")
		self.assertTrue(run(PermissionNotice.notify(guild, channel=channel, missing=["manage_threads"], throttle=False)),
		                "commands always get an answer")


class TestGuildCheck(NoticeTestCase) :

	def test_reports_missing_server_permissions(self) :
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock()
		with patch.object(notice_module, "check_missing_guild_permissions", return_value=["manage_threads"]) :
			self.assertEqual(run(PermissionNotice.check_guild(make_guild(owner=owner))), ["manage_threads"])
		owner.send.assert_awaited_once()

	def test_quiet_when_everything_is_granted(self) :
		owner = MagicMock(spec=discord.Member)
		owner.send = AsyncMock()
		with patch.object(notice_module, "check_missing_guild_permissions", return_value=None) :
			self.assertEqual(run(PermissionNotice.check_guild(make_guild(owner=owner))), [])
		owner.send.assert_not_awaited()


if __name__ == "__main__" :
	unittest.main()
