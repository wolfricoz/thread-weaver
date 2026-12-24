"""Tests for the starboard (classes/engagement/Starboard.py, listeners/Starboard.py, /starboard, overhaul item 08-3).

The server and its channels are real discord.py objects; messages, reactions and Discord's answers are faked. Runs
against the test database, and the queue is drained by hand.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.engagement import Starboard
from classes.gdpr import Registry
from classes.kernel import Scheduler, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.support.PermissionNotice import PermissionNotice
from database.transactions.StarboardTransactions import StarboardTransactions
from listeners.Starboard import StarboardListener
from modules.Starboard import StarboardCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_counting as base
from tests.test_modules.test_counting import (BOT_ROLE, CHANNEL, FRIEND, GUILD, MEMBER, MODULE, OTHER_CHANNEL, OWNER, RED,
                                              STAFF, http_error)

BOARD, NEW_BOARD, FORUM, POST = 401, 402, 403, 4030
EVERYONE = GUILD


class StarboardCase(base.EngagementCase) :
	"""A server with a starboard, and members who star."""

	def setUp(self) :
		super().setUp()
		Starboard.forget()
		self.addCleanup(Starboard.forget)
		self.config[ConfigMapping.STARBOARD_CHANNEL] = str(BOARD)
		self.rows = StarboardTransactions()
		self.board = self.channel(BOARD)
		self.known = {}  # every message Discord has
		self.copies = {}  # the copies on the starboard, by id
		self.asked = 0  # how often Discord was asked who starred
		self.listener = StarboardListener(self.bot)
		self.edit_error = self.delete_error = None

		async def fetch(channel, message_id) :
			if message_id not in self.known :
				raise http_error(404)
			return self.known[message_id]

		async def send(channel, content, *, embed, view, allowed_mentions) :
			self.silent(allowed_mentions)
			copy = SimpleNamespace(id=9000 + len(self.copies), channel=channel.id, content=content, embed=embed, view=view)
			copy.delete = AsyncMock(side_effect=lambda : self.copies.pop(copy.id))
			self.copies[copy.id] = copy
			return copy

		async def edit(message, *, content, embed, allowed_mentions) :
			self.silent(allowed_mentions)
			if self.edit_error or message.id not in self.copies :
				raise self.edit_error or http_error(404)
			self.copies[message.id].content, self.copies[message.id].embed = content, embed

		async def delete(message) :
			if self.delete_error :
				raise self.delete_error
			if self.copies.pop(message.id, None) is None :
				raise http_error(404)

		for target, name, fake in ((discord.TextChannel, "fetch_message", fetch), (discord.TextChannel, "send", send),
		                           (discord.PartialMessage, "edit", edit), (discord.PartialMessage, "delete", delete)) :
			self.start(patch.object(target, name, fake))

	def silent(self, allowed_mentions) :
		self.assertEqual(allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())

	def channel(self, channel_id, nsfw=False, kind=discord.TextChannel, **data) :
		channel = kind(state=self.server.state, guild=self.guild, data={
			"id" : channel_id, "name" : "c", "type" : 15 if kind is discord.ForumChannel else 0, "position" : 0, "nsfw" : nsfw,
			"permission_overwrites" : [], **data})
		self.guild._add_channel(channel)
		return channel

	def hide(self, channel, *seen_by) :
		"""Hides a channel from everyone but these roles."""
		view = str(discord.Permissions(view_channel=True).value)
		channel._fill_overwrites({"permission_overwrites" : [
			{"id" : EVERYONE, "type" : 0, "allow" : "0", "deny" : view},
			*({"id" : role, "type" : 0, "allow" : view, "deny" : "0"} for role in seen_by)]})

	def write(self, content="Hello @everyone", author=MEMBER, channel=None, **attributes) :
		message = self.message(content, author, channel, attachments=[], embeds=[], reactions=[], jump_url="https://m",
		                       created_at=datetime.now(timezone.utc), **attributes)
		self.known[message.id] = message
		return message

	def reactions(self, message, *users, emoji="⭐", burst=()) :
		reaction = SimpleNamespace(emoji=emoji, count=len(users) + len(burst), burst_count=len(burst))

		async def who(*, limit, after, type) :
			self.asked += 1
			listed = burst if type == discord.ReactionType.burst else users
			for user_id in sorted(u for u in listed if u > after.id)[:limit] :
				yield SimpleNamespace(id=user_id)

		reaction.users = who
		message.reactions = [reaction] if reaction.count else []

	async def star(self, message, *users, emoji="⭐", drain=True, **options) :
		"""The message now has the stars of these users."""
		self.reactions(message, *users, emoji=emoji, **options)
		await self.listener.on_raw_reaction_add(SimpleNamespace(
			guild_id=GUILD, channel_id=message.channel.id, message_id=message.id,
			emoji=discord.PartialEmoji.from_str(emoji)))
		if drain :
			await self.drain()

	async def starred(self, **options) :
		message = self.write(**options)
		await self.star(message, 21, 22, 23)
		return message

	def only_copy(self) :
		copy, = self.copies.values()
		return copy


class TestStars(StarboardCase) :

	async def test_at_the_threshold_it_is_posted_once(self) :
		message = self.write()
		await self.star(message, 21, 22)
		self.assertEqual((self.copies, self.asked), ({}, 0))
		await self.star(message, 21, 22, 23)
		copy = self.only_copy()
		self.assertEqual((copy.channel, copy.content), (BOARD, f"⭐ **3** in <#{CHANNEL}>"))
		self.assertEqual((copy.embed.description, copy.embed.author.name), ("Hello @everyone", f"user{MEMBER}"))
		self.assertEqual(copy.view.children[0].url, "https://m")
		await self.star(message, 21, 22, 23, 24)
		self.assertEqual(self.only_copy().content, f"⭐ **4** in <#{CHANNEL}>")
		entry = self.rows.get(message.id)
		self.assertEqual((entry.author_id, entry.channel_id, entry.stars), (MEMBER, CHANNEL, 4))
		columns = {column.name for column in entry.__table__.columns}
		self.assertFalse(columns & {"content", "text", "embed"}, "only ids are stored")

	async def test_after_a_restart_too(self) :
		message = await self.starred()
		Starboard.forget()
		await self.star(message, 21, 22, 23, 24)
		self.assertIn("**4**", self.only_copy().content)

	async def test_many_stars_at_once(self) :
		message = self.write()
		for _ in range(6) :
			await self.star(message, 21, 22, 23, drain=False)
		self.assertEqual(len(Queue().normal_priority_queue), 1)
		self.close_queue()  # as /restart_queue does
		await self.star(message, 21, 22, 23)
		self.only_copy()

	async def test_dropping_below_removes_it(self) :
		message = await self.starred()
		self.reactions(message, 21, 22)
		await self.listener.on_raw_reaction_remove(SimpleNamespace(
			guild_id=GUILD, channel_id=CHANNEL, message_id=message.id, emoji=discord.PartialEmoji(name="⭐")))
		await self.drain()
		self.assertEqual((self.copies, self.rows.get(message.id)), ({}, None))
		await self.star(message, 21, 22, 23)
		self.only_copy()

	async def test_all_reactions_cleared(self) :
		for event, extra in (("on_raw_reaction_clear", {}),
		                     ("on_raw_reaction_clear_emoji", {"emoji" : discord.PartialEmoji(name="⭐")})) :
			message = await self.starred()
			self.reactions(message)
			await getattr(self.listener, event)(SimpleNamespace(guild_id=GUILD, channel_id=CHANNEL, message_id=message.id, **extra))
			await self.drain()
			self.assertEqual(self.copies, {})

	async def test_the_authors_own_star_does_not_count(self) :
		message = self.write()
		await self.star(message, MEMBER, 21, 22)
		self.assertEqual(self.copies, {})
		await self.star(message, MEMBER, 21, 22, 23)
		self.assertIn("**3**", self.only_copy().content)
		other = self.write()
		await self.star(other, 21, 22, burst=(MEMBER,))
		self.assertEqual(len(self.copies), 1)

	async def test_another_emoji_and_number(self) :
		self.config[ConfigMapping.STARBOARD_THRESHOLD] = "1"
		self.config[ConfigMapping.STARBOARD_EMOJI] = "<:old:12345678901234567>"
		message = self.write()
		await self.star(message, 21)
		self.assertEqual(self.copies, {})
		await self.star(message, 21, emoji="<:renamed:12345678901234567>")
		self.assertEqual(len(self.copies), 1)
		self.assertTrue(Starboard.is_star("❤️", "❤"))
		self.assertFalse(Starboard.is_star("❤️", "⭐"))

	async def test_not_from_the_starboard_itself_or_while_off(self) :
		await self.star(self.write(channel=self.board), 21, 22, 23)
		self.config[MODULE] = "DISABLED"
		await self.starred()
		self.config[MODULE] = "ENABLED"
		del self.config[ConfigMapping.STARBOARD_CHANNEL]
		await self.starred()
		self.assertEqual(self.copies, {})

	async def test_a_copy_staff_deleted_stays_away(self) :
		message = await self.starred()
		self.copies.clear()
		await self.star(message, 21, 22, 23, 24)
		self.assertEqual(self.copies, {})

	async def test_a_copy_that_cannot_be_saved_is_taken_back(self) :
		with patch.object(StarboardTransactions, "add", side_effect=SQLAlchemyError("no")), self.assertLogs(level="ERROR") :
			await self.starred()
		self.assertEqual(self.copies, {})

	async def test_another_starboard_keeps_the_old_copies(self) :
		message = await self.starred()
		self.channel(NEW_BOARD)
		self.config[ConfigMapping.STARBOARD_CHANNEL] = str(NEW_BOARD)
		await self.star(message, 21, 22, 23, 24)
		self.assertEqual((self.only_copy().channel, "**4**" in self.only_copy().content), (BOARD, True))
		await self.starred()
		self.assertEqual(sorted(copy.channel for copy in self.copies.values()), [BOARD, NEW_BOARD])

	async def test_missing_permissions(self) :
		message = await self.starred()
		self.edit_error = http_error(403)
		await self.star(message, 21, 22, 23, 24)
		self.assertEqual(self.notice.await_args.kwargs["purpose"], "fill the starboard")


class TestWhoMaySee(StarboardCase) :

	async def test_age_restricted(self) :
		adult = self.channel(410, nsfw=True)
		await self.starred(channel=adult)
		self.assertEqual(self.copies, {})
		self.config[ConfigMapping.STARBOARD_CHANNEL] = "411"
		self.channel(411, nsfw=True)
		await self.starred(channel=adult)
		self.assertEqual(self.only_copy().channel, 411)

	async def test_a_channel_that_becomes_age_restricted(self) :
		message = await self.starred()
		self.guild.get_channel(CHANNEL).nsfw = True
		await self.star(message, 21, 22, 23, 24)
		self.assertEqual(self.copies, {})

	async def test_hidden_channels(self) :
		staff_only = self.channel(412)
		self.hide(staff_only, base.STAFF_ROLE)
		await self.starred(channel=staff_only)
		self.assertEqual(self.copies, {})
		self.hide(self.board, base.STAFF_ROLE)
		await self.starred(channel=staff_only)
		self.assertEqual(len(self.copies), 1)

	async def test_a_server_that_is_hidden_until_verified(self) :
		self.hide(self.board, RED)
		self.hide(self.guild.get_channel(CHANNEL), RED)
		await self.starred()
		self.assertEqual(len(self.copies), 1)

	async def test_private_threads(self) :
		thread = MagicMock(spec=discord.Thread, id=5, parent_id=CHANNEL)
		thread.parent = self.guild.get_channel(CHANNEL)
		thread.is_private.return_value = True
		self.assertFalse(Starboard.may_show(thread, self.board))
		thread.is_private.return_value = False
		self.assertTrue(Starboard.may_show(thread, self.board))
		thread.parent = None
		self.assertFalse(Starboard.may_show(thread, self.board))


class TestCopies(StarboardCase) :

	def file(self, url, kind="image/png", spoiler=False) :
		return SimpleNamespace(url=url, content_type=kind, is_spoiler=lambda : spoiler)

	async def test_pictures_and_files(self) :
		message = self.write()
		message.attachments = [self.file("hidden", spoiler=True), self.file("doc", "text/plain"), self.file("first"),
		                       self.file("second")]
		await self.star(message, 21, 22, 23)
		self.assertEqual((self.only_copy().embed.image.url, self.only_copy().embed.footer.text),
		                 ("first", "3 more files in the original"))
		message.attachments = [self.file("hidden", spoiler=True)]
		_, embed = Starboard.build(message, message.channel, "⭐", 3)
		self.assertEqual((embed.image.url, embed.footer.text), (None, "1 file in the original"))

	def test_a_linked_picture(self) :
		linked = discord.Embed.from_dict({"type" : "image", "thumbnail" : {"url" : "pic"}})
		message = self.write("https://pic")
		message.embeds = [linked]
		self.assertEqual(Starboard.first_image(message), "pic")
		message.content = "||https://pic||"
		self.assertIsNone(Starboard.first_image(message))

	async def test_an_edit_reaches_the_copy(self) :
		message = await self.starred()
		message.content = "Without my address"
		await self.listener.on_raw_message_edit(SimpleNamespace(guild_id=GUILD, channel_id=CHANNEL, message_id=message.id))
		await self.drain()
		self.assertEqual(self.only_copy().embed.description, "Without my address")
		await self.listener.on_raw_message_edit(SimpleNamespace(guild_id=GUILD, channel_id=CHANNEL, message_id=1))
		self.assertTrue(Queue().empty())

	async def test_a_forum_post_is_shown_as_the_whole_post(self) :
		forum = self.channel(FORUM, kind=discord.ForumChannel, available_tags=[])
		thread = MagicMock(spec=discord.Thread, id=POST, parent_id=FORUM, mention=f"<#{POST}>", jump_url="https://post",
		                   message_count=12, applied_tags=[SimpleNamespace(name="Help"), SimpleNamespace(name="PC")])
		thread.name, thread.parent = "My question", forum
		thread.is_private.return_value = False
		thread.fetch_message = AsyncMock(side_effect=lambda message_id : self.known[message_id])
		self.start(patch.object(discord.Guild, "get_channel_or_thread",
		                        lambda guild, i : thread if i == POST else guild.get_channel(i)))
		opening = self.write("How?", channel=thread, id=POST)
		await self.star(opening, 21, 22, 23)
		embed = self.only_copy().embed
		self.assertEqual((embed.title, embed.url, embed.description), ("My question", "https://post", "How?"))
		self.assertEqual({field.name : field.value for field in embed.fields}, {"Tags" : "Help, PC", "Replies" : "12"})
		self.assertEqual(self.rows.get(POST).parent_id, FORUM)
		reply = self.write("Like this", channel=thread)
		await self.star(reply, 21, 22, 23)
		self.assertIsNone(list(self.copies.values())[1].embed.title)
		await self.listener.on_guild_channel_delete(forum)
		await self.drain()
		self.assertEqual((self.copies, self.rows.servers()), ({}, set()))


class TestRemoval(StarboardCase) :

	async def test_the_original_is_deleted(self) :
		"""Also when the module is off."""
		first, second, third = await self.starred(), await self.starred(), await self.starred()
		Starboard.forget()
		self.config[MODULE] = "DISABLED"
		await self.listener.on_raw_message_delete(SimpleNamespace(guild_id=GUILD, message_id=first.id))
		await self.drain()
		self.assertEqual(len(self.copies), 2)
		await self.listener.on_raw_bulk_message_delete(SimpleNamespace(guild_id=GUILD, message_ids={second.id, third.id, 1}))
		await self.drain()
		self.assertEqual((self.copies, self.rows.servers()), ({}, set()))

	async def test_its_thread_or_channel_is_deleted(self) :
		await self.starred()
		await self.listener.on_raw_thread_delete(SimpleNamespace(guild_id=GUILD, thread_id=CHANNEL))
		await self.drain()
		self.assertEqual(self.copies, {})

	async def test_gone_before_the_update_ran(self) :
		message = await self.starred()
		await self.star(message, 21, 22, 23, 24, drain=False)
		del self.known[message.id]
		await self.drain()
		self.assertEqual(self.copies, {})

	async def test_the_starboard_is_deleted(self) :
		message = await self.starred()
		await self.listener.on_guild_channel_delete(self.board)
		self.assertIsNone(self.rows.get(message.id))

	async def test_tried_again_when_discord_fails(self) :
		message = await self.starred()
		self.delete_error = http_error(500)
		with self.assertLogs(level="WARNING") :
			await self.listener.on_raw_message_delete(SimpleNamespace(guild_id=GUILD, message_id=message.id))
			await self.drain()
		self.assertEqual(len(self.copies), 1)
		self.delete_error = None
		Scheduler.run_due(datetime.now(timezone.utc) + timedelta(hours=1, minutes=1))
		await self.drain()
		self.assertEqual((self.copies, self.rows.get(message.id), Scheduler.pending(GUILD)), ({}, None, []))

	async def test_the_author_has_their_data_removed(self) :
		await self.starred()
		kept = self.write(author=FRIEND)
		await self.star(kept, 21, 22, 23)
		self.assertEqual(Registry.erase(MEMBER), [])
		self.assertEqual(Registry.erase(MEMBER), [])
		Scheduler.run_due(datetime.now(timezone.utc) + timedelta(seconds=5))
		await self.drain()
		self.assertEqual(self.only_copy().embed.author.name, f"user{FRIEND}")
		self.assertIsNotNone(self.rows.get(kept.id))


class TestCommands(StarboardCase) :

	def setUp(self) :
		super().setUp()
		self.start(patch.object(ConfigData(), "add_key", side_effect=lambda guild_id, key, value, overwrite :
		self.config.update({key : value})))
		self.start(patch.object(ConfigData(), "remove_key", side_effect=lambda guild_id, key : self.config.pop(key, None)))

	async def use(self, command, *args, user=OWNER, **options) -> str :
		click = self.click(user)
		await command.callback(StarboardCommands(None), click, *args, **options)
		return click.answer

	async def test_set_up_and_change(self) :
		self.config.pop(ConfigMapping.STARBOARD_CHANNEL)
		self.assertIn(f"3 ⭐ or more are copied to <#{BOARD}>", await self.use(StarboardCommands.setup_channel, self.board))
		await self.use(StarboardCommands.setup_channel, self.board, stars=1, emoji="❤️")
		self.assertIn("1 ❤️ or more", await self.use(StarboardCommands.setup_channel, self.board))
		self.assertIn("isn't an emoji", await self.use(StarboardCommands.setup_channel, self.board, emoji="star"))
		self.assertEqual(Starboard.settings(GUILD), Starboard.Settings(BOARD, 1, "❤️"))

	async def test_missing_permissions(self) :
		self.server.permit(BOT_ROLE, view_channel=True)
		self.config.pop(ConfigMapping.STARBOARD_CHANNEL)
		with patch.object(PermissionNotice, "respond", AsyncMock()) as respond :
			await self.use(StarboardCommands.setup_channel, self.board)
		self.assertIn("embed_links", respond.await_args.kwargs["missing"])
		self.assertIsNone(Starboard.settings(GUILD))

	async def test_stop_keeps_the_copies(self) :
		message = await self.starred()
		self.assertIn("is off", await self.use(StarboardCommands.stop))
		self.assertIn("no starboard", await self.use(StarboardCommands.stop))
		self.only_copy()
		await self.listener.on_raw_message_delete(SimpleNamespace(guild_id=GUILD, message_id=message.id))
		await self.drain()
		self.assertEqual(self.copies, {})

	async def test_who_may(self) :
		for command in (StarboardCommands.setup_channel, StarboardCommands.stop) :
			check, = command.checks
			self.assertTrue(check(self.click(STAFF)))
			self.assertFalse(check(self.click(MEMBER)))
		StaffScopes._cache[GUILD] = (StaffScopes.Group(base.STAFF_ROLE, "admin", frozenset({StaffScopes.MANAGE_ENGAGEMENT}),
		                                               frozenset({OTHER_CHANNEL})),)
		self.assertIn("can't", await self.use(StarboardCommands.setup_channel, self.board, user=STAFF))
		self.assertIn("can't", await self.use(StarboardCommands.stop, user=STAFF))


if __name__ == "__main__" :
	unittest.main()
