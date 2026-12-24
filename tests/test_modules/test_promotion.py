"""Tests for thread promotion (classes/discordcontrollers/forum/Promotion.py, /promote, overhaul item 02-10).

Both targets work, the original gets its note, and it's premium and staff only. Runs against the test database;
Discord is stubbed.
"""
import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import Promotion  # noqa: E402
from classes.discordcontrollers.forum.PostThreads import track_existing  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from modules.Promotion import PostPromotion  # noqa: E402
from views.forum.PromoteSelect import PromoteSelect  # noqa: E402

GUILD, FORUM, OTHER_FORUM, CHANNEL, THREAD, OWNER, STAFF, BOT = 1401, 14010, 14011, 14012, 140100, 1, 2, 9
ALL = discord.Permissions.all()


def run(coro) :
	return asyncio.run(coro)


class PromotionTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		ForumThreadTransactions().add(THREAD, GUILD, FORUM, OWNER)
		self.patches = [patch.dict(ConfigData().data, {str(GUILD) : {Modules.get(Modules.FORUMS).key : "ENABLED"}}),
		                patch.object(AccessControl(), "premium", [GUILD])]
		for p in self.patches :
			p.start()
		self.staff = self.member(STAFF, manage_messages=True)
		self.guild = SimpleNamespace(id=GUILD, me=SimpleNamespace(id=BOT))
		self.forum = self.target(discord.ForumChannel, FORUM)
		self.thread = MagicMock(spec=discord.Thread, id=THREAD, parent_id=FORUM, archived=False, owner_id=OWNER,
		                        jump_url="https://discord.com/original", applied_tags=[self.tag(1, "Bug")])
		self.thread.name, self.thread.parent, self.thread.guild = "How to @everyone", self.forum, self.guild
		self.thread.starter_message = SimpleNamespace(
			content="x" * 1500, attachments=[1, 2], author=SimpleNamespace(
				display_name="Sam", display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/a.png")))
		self.thread.send = AsyncMock()

		async def edit(**changes) :
			self.thread.archived = changes.get("archived", self.thread.archived)

		self.thread.edit = AsyncMock(side_effect=edit)
		self.channel = self.target(discord.TextChannel, CHANNEL)
		self.channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/summary"))
		self.other = self.target(discord.ForumChannel, OTHER_FORUM)
		self.other.available_tags = [self.tag(11, "bug"), self.tag(12, "News")]
		self.other.flags = SimpleNamespace(require_tag=False)
		self.other.create_thread = AsyncMock(return_value=SimpleNamespace(thread=SimpleNamespace(mention="<#77>")))

	def tearDown(self) :
		for p in self.patches :
			p.stop()
		drop_bot_database()

	def tag(self, tag_id, name) :
		return SimpleNamespace(id=tag_id, name=name)

	def member(self, user_id, **permissions) :
		return SimpleNamespace(id=user_id, mention=f"<@{user_id}>", roles=[],
		                       guild_permissions=discord.Permissions(**permissions))

	def target(self, kind, channel_id, denied=()) :
		"""A channel where these user ids can't do anything."""
		channel = MagicMock(spec=kind, id=channel_id, mention=f"<#{channel_id}>", nsfw=False)
		channel.permissions_for = lambda who : discord.Permissions.none() if who.id in denied else ALL
		return channel

	def promote(self, target, by=None, **kwargs) :
		return run(Promotion.promote(self.thread, target, by or self.staff, **kwargs))


class TestTargets(PromotionTestCase) :

	def test_to_a_channel(self) :
		result = self.promote(self.channel, comment="Worth reading, @everyone")
		self.assertTrue(result.ok)
		self.assertIn("https://discord.com/summary", result.message)
		sent = self.channel.send.call_args
		embed = sent.kwargs["embed"]
		self.assertEqual((embed.title, embed.url), ("How to @everyone", "https://discord.com/original"))
		self.assertEqual(len(embed.description), Promotion.SUMMARY + 1)
		self.assertEqual(embed.footer.text, "2 attachment(s) in the original post")
		self.assertEqual(sent.kwargs["view"].children[0].url, "https://discord.com/original")
		self.assertIn("Worth reading", sent.args[0])
		self.assertFalse(sent.kwargs["allowed_mentions"].everyone, "nothing in it can ping")
		self.assertIn("https://discord.com/summary", self.thread.send.call_args.args[0])

	def test_to_a_forum(self) :
		result = self.promote(self.other)
		self.assertIn("<#77>", result.message)
		made = self.other.create_thread.call_args.kwargs
		self.assertEqual((made["name"], [t.id for t in made["applied_tags"]]), ("How to @everyone", [11]))
		self.assertEqual(len(made["embed"].description), 1500)
		self.assertFalse(made["allowed_mentions"].everyone)
		self.assertIn("<#77>", self.thread.send.call_args.args[0])

	def test_forum_that_requires_a_tag(self) :
		self.other.flags.require_tag = True
		self.assertTrue(self.promote(self.other).ok)
		self.thread.applied_tags = []
		result = self.promote(self.other)
		self.assertFalse(result.ok)
		self.assertIn("requires a tag", result.message)

	def test_first_message_deleted(self) :
		self.thread.starter_message = None
		self.thread.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "gone"))
		self.assertTrue(self.promote(self.channel).ok)
		self.assertIsNone(self.channel.send.call_args.kwargs["embed"].description)

	def test_closed_post_is_closed_again(self) :
		self.thread.archived = True
		self.promote(self.channel)
		self.thread.send.assert_awaited_once()
		self.assertTrue(self.thread.archived)
		self.assertIsNotNone(ForumThreadTransactions().get(THREAD).closed_at)

	def test_note_fails(self) :
		self.thread.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		result = self.promote(self.channel)
		self.assertTrue(result.ok)
		self.assertIn("couldn't leave a note", result.message)


class TestRefused(PromotionTestCase) :

	def test_who_and_where(self) :
		cases = {
			"Only staff"            : lambda : self.promote(self.channel, by=self.member(OWNER)),
			"already in that forum" : lambda : self.promote(self.forum),
			"yourself"              : lambda : self.promote(self.target(discord.TextChannel, CHANNEL, denied=[STAFF])),
			"I'm missing"           : lambda : self.promote(self.target(discord.TextChannel, CHANNEL, denied=[BOT])),
		}
		for text, attempt in cases.items() :
			with self.subTest(text) :
				result = attempt()
				self.assertFalse(result.ok)
				self.assertIn(text, result.message)
		with patch.object(AccessControl(), "premium", []) :
			self.assertIn("premium", self.promote(self.channel).message)
		self.channel.send.assert_not_awaited()
		self.thread.send.assert_not_awaited()

	def test_age_restricted(self) :
		self.forum.nsfw = True
		self.assertIn("age-restricted", self.promote(self.channel).message)
		self.channel.nsfw = True
		self.assertTrue(self.promote(self.channel).ok)

	def test_outside_a_forum_post(self) :
		self.assertIn("inside a forum post", Promotion.refusal(self.channel, self.staff))


class TestCommands(PromotionTestCase) :

	def setUp(self) :
		super().setUp()
		self.tree = MagicMock()
		self.cog = PostPromotion(SimpleNamespace(tree=self.tree))

	def interaction(self, user=None) :
		inter = MagicMock(channel=self.thread, user=user or self.staff, guild=SimpleNamespace(id=GUILD))
		for name in ("defer", "send_message", "edit_message") :
			setattr(inter.response, name, AsyncMock())
		inter.followup.send, inter.edit_original_response = AsyncMock(), AsyncMock()
		return inter

	def test_command_replies_privately(self) :
		inter = self.interaction()
		run(PostPromotion.promote.callback(self.cog, inter, self.channel))
		self.assertTrue(inter.followup.send.call_args.kwargs["ephemeral"])
		inter = self.interaction(self.member(OWNER))
		run(PostPromotion.promote.callback(self.cog, inter, self.channel))
		self.assertTrue(inter.response.send_message.call_args.kwargs["ephemeral"])
		self.assertEqual(self.channel.send.await_count, 1)

	def test_menu_opens_the_picker(self) :
		run(self.cog.cog_load())
		self.tree.add_command.assert_called_once_with(self.cog.menu)
		inter = self.interaction()
		run(self.cog.promote_menu(inter, MagicMock()))
		self.assertIsInstance(inter.response.send_message.call_args.kwargs["view"], PromoteSelect)
		run(self.cog.cog_unload())
		self.tree.remove_command.assert_called_once()

	def test_menu_respects_the_module_switch(self) :
		with patch.object(Modules, "is_enabled", return_value=False), self.assertRaises(Modules.ModuleDisabled) :
			run(self.cog.promote_menu(self.interaction(), MagicMock()))

	def test_picker_promotes_to_the_real_channel(self) :
		async def go() :
			view = PromoteSelect(self.thread)
			inter = self.interaction()
			inter.guild.get_channel = {CHANNEL : self.channel}.get
			await view.pick.callback.callback(view, inter, SimpleNamespace(values=[SimpleNamespace(id=CHANNEL)]))
			self.assertIn("Promoted", inter.edit_original_response.call_args.kwargs["content"])
			self.assertTrue(view.is_finished())

		run(go())


class TestBotsOwnPosts(PromotionTestCase) :

	def test_a_promoted_post_is_not_treated_as_a_members_post(self) :
		from listeners.ThreadAutoMod import ThreadAutoMod
		cog = ThreadAutoMod(SimpleNamespace(user=SimpleNamespace(id=BOT)))
		message = SimpleNamespace(id=5, guild=self.guild, channel=self.thread, author=SimpleNamespace(id=BOT))
		with patch("listeners.ThreadAutoMod.AutoMod") as automod, patch.object(ConfigData(), "is_ignored", return_value=False) :
			run(cog.on_message(message))
		automod.return_value.run.assert_not_called()
		self.thread.id, self.thread.owner_id, self.thread.created_at = 5, BOT, datetime.now(timezone.utc)
		self.assertIsNone(track_existing(self.thread), "so it's never nudged either")


if __name__ == "__main__" :
	unittest.main()
