"""Tests for /purge (classes/moderation/Purge.py, views/moderation/PurgeConfirm.py, overhaul item 03-11).

The server and its channel are real discord.py objects; the messages in it and Discord's answers are faked. Runs
against the test database, and the queue is drained by hand.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

from classes.kernel import Modules, StaffScopes
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation import Purge
from classes.support.PermissionNotice import PermissionNotice
from listeners.MessageLogs import MessageLogs
from modules.Purge import PurgeCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_counting as base
from tests.test_modules.test_counting import (BOT, BOT_ROLE, CHANNEL, FRIEND, GUILD, MEMBER, OTHER_CHANNEL, OWNER, STAFF,
                                              STAFF_ROLE, http_error)

MODERATION = Modules.get(Modules.MODERATION).key
LOGGING = Modules.get(Modules.LOGGING).key
SECRET = "the-secret-words"
READ = {"view_channel" : True, "read_message_history" : True}


class PurgeCase(base.EngagementCase) :
	"""A channel with messages in it. `messages` is what Discord has, the newest first."""

	def setUp(self) :
		super().setUp()
		self.config.update({MODERATION : "ENABLED", LOGGING : "ENABLED", ConfigMapping.LOG_CHANNEL : "999"})
		self.server.permit(STAFF_ROLE, manage_messages=True, **READ)
		self.server.permit(BOT_ROLE, manage_messages=True, **READ)
		self.channel = self.guild.get_channel(CHANNEL)
		self.user(BOT)._user.bot = True
		self.messages = []
		self.bulks, self.singles, self.paces = [], [], []
		self.bulk_error = self.single_error = None
		self.cog = PurgeCommands(None)
		self.logs = MessageLogs(self.bot)
		Purge._one_by_one.clear()
		self.addCleanup(Purge._one_by_one.clear)

		async def history(channel, *, limit, before, after, oldest_first) :
			self.assertFalse(oldest_first)
			fits = [m for m in self.messages if (not before or m.created_at < before) and (not after or m.created_at > after)]
			for message in fits[:limit] :
				yield message

		async def pins(channel, *, limit) :
			self.assertIsNone(limit)
			for message in [m for m in self.messages if m.pinned] :
				yield message

		async def delete_messages(channel, targets, *, reason) :
			self.assertLessEqual(len(targets), 100)
			if self.bulk_error :
				raise self.bulk_error
			self.bulks.append(len(targets))
			self.remove({target.id for target in targets})

		async def delete(message) :
			if self.single_error :
				raise self.single_error
			if not self.remove({message.id}) :
				raise http_error(404)
			self.singles.append(message.id)
			await self.logs.on_raw_message_delete(SimpleNamespace(
				guild_id=GUILD, channel_id=CHANNEL, message_id=message.id, cached_message=None))

		for target, name, fake in ((discord.TextChannel, "history", history), (discord.TextChannel, "pins", pins),
		                           (discord.TextChannel, "delete_messages", delete_messages),
		                           (discord.PartialMessage, "delete", delete)) :
			self.start(patch.object(target, name, fake))

	def remove(self, ids) :
		before = len(self.messages)
		self.messages = [m for m in self.messages if m.id not in ids]
		return before - len(self.messages)

	def write(self, content="hello", author=MEMBER, days=0.0, **attributes) :
		"""A message from this many days ago."""
		when = datetime.now(timezone.utc) - timedelta(days=days)
		message = MagicMock(spec=discord.Message, id=discord.utils.time_snowflake(when) + len(self.messages) % 4000,
		                    content=content, author=self.user(author), created_at=when, attachments=[], embeds=[],
		                    pinned=False, type=discord.MessageType.default)
		message.configure_mock(**attributes)
		self.messages.append(message)
		self.messages.sort(key=lambda m : m.id, reverse=True)
		return message

	def fill(self, new=0, old=0) :
		for i in range(new) :
			self.write(days=i / 1000)
		for i in range(old) :
			self.write(days=20 + i / 1000)

	async def ask(self, amount=1000, by=STAFF, **options) :
		"""Runs /purge. The answer is in .answer; .view has the buttons if there is something to delete."""
		click = self.click(by)
		click.view = None

		async def followup(text, *, ephemeral, allowed_mentions, view=None) :
			self.assertTrue(ephemeral)
			self.assertEqual(allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())
			click.answers.append(text)
			click.view = view or click.view

		click.followup.send = AsyncMock(side_effect=followup)
		await self.cog.purge.callback(self.cog, click, amount, **options)
		return click

	async def press(self, asked, user=STAFF, button="confirm") :
		click = self.click(user)
		click.reports = []

		async def edit(*, content, allowed_mentions) :
			click.reports.append(content)

		click.edit_original_response = edit
		if await asked.view.interaction_check(click) :
			await getattr(asked.view, button).callback(click)
		return click

	async def finish(self) :
		"""Empties the queue; the pause between old messages is skipped."""
		loop = asyncio.get_running_loop()

		def at_once(delay, call) :
			self.paces.append(delay)
			call()

		with patch.object(loop, "call_later", side_effect=at_once) :
			while not Queue().empty() :
				await Queue()._run_next()

	async def purge(self, amount=1000, **options) :
		click = await self.press(await self.ask(amount, **options))
		await self.finish()
		return click

	def logged(self, category) :
		return [call.args[2] for call in self.log.call_args_list if call.args[1] == category]


class TestFilters(PurgeCase) :

	async def matches(self, **options) :
		"""The contents of what would be deleted."""
		asked = await self.ask(**options)
		ids = {target.id for target in asked.view.targets} if asked.view else set()
		return {m.content for m in self.messages if m.id in ids}

	async def test_each_filter(self) :
		self.write("plain")
		self.write("by a friend", FRIEND)
		self.write("beep", BOT)
		self.write("file", attachments=[1])
		self.write("card", embeds=[1])
		self.write("see HTTPS://example.com")
		self.write("Order 66")
		self.write("ancient", days=30)
		self.assertEqual(len(await self.matches()), 8)
		for options, expected in (
				({"user" : self.user(FRIEND)}, {"by a friend"}),
				({"bots" : True}, {"beep"}),
				({"attachments" : True}, {"file"}),
				({"embeds" : True}, {"card"}),
				({"links" : True}, {"see HTTPS://example.com"}),
				({"text" : "ORDER"}, {"Order 66"}),
				({"regex" : r"\d{2}$"}, {"Order 66"}),
				({"older_than" : "14 days"}, {"ancient"}),
				({"text" : "e", "user" : self.user(FRIEND)}, {"by a friend"}),
				({"text" : "beep", "user" : self.user(FRIEND)}, set())) :
			with self.subTest(options=options) :
				self.assertEqual(await self.matches(**options), expected)
		self.assertNotIn("ancient", await self.matches(newer_than="2h"))

	async def test_what_always_stays(self) :
		self.write("pinned", pinned=True)
		self.write("system", type=discord.MessageType.recipient_add)
		self.write("opening", id=CHANNEL)
		self.assertIn("nothing to delete", (await self.ask()).answer)

	async def test_bad_input(self) :
		self.write()
		for options, expected in (({"regex" : "("}, ""), ({"newer_than" : "soon"}, "I don't understand `soon`"),
		                          ({"newer_than" : "1h", "older_than" : "2h"}, "No message is that new")) :
			asked = await self.ask(**options)
			self.assertIsNone(asked.view)
			self.assertTrue(asked.answer)
			self.assertIn(expected, asked.answer)
		self.assertEqual(await self.matches(newer_than="99999 days"), {"hello"})  # before Discord existed
		for text in ("9999999 days", "99999999999999 days") :
			asked = await self.ask(newer_than=text)
			self.assertIsNone(asked.view)
			self.assertTrue(asked.answer)

	async def test_the_search_stops(self) :
		self.fill(new=20)
		with patch.object(Purge, "SCAN", 10) :
			asked = await self.ask(by=OWNER)
			self.assertEqual(len(asked.view.targets), 10)
			self.assertIn("only looked at the newest 10", asked.answer)
			self.assertIn("in the newest 10 messages", (await self.ask(bots=True)).answer)


class TestDryRun(PurgeCase) :

	async def test_nothing_is_deleted_before_confirming(self) :
		self.fill(new=8, old=2)
		self.write(f"{SECRET} @everyone " + "x" * 500)
		asked = await self.ask()
		self.assertIn("delete **11** messages", asked.answer)
		self.assertIn("2 of them are older than 14 days", asked.answer)
		self.assertEqual(asked.answer.count("\n- "), Purge.EXAMPLES)
		self.assertIn(SECRET, asked.answer)
		self.assertLess(len(asked.answer), 2000)
		self.assertEqual((len(self.messages), Queue().empty()), (11, True))

	async def test_cancel(self) :
		self.fill(new=3)
		asked = await self.ask()
		click = await self.press(asked, button="cancel")
		self.assertIn("Nothing was deleted", click.acknowledged["content"])
		self.assertEqual((len(self.messages), Queue().empty(), asked.view.is_finished()), (3, True, True))

	async def test_exactly_what_was_shown_is_deleted(self) :
		self.fill(new=5)
		asked = await self.ask()
		later = self.write("posted after the preview")
		await self.press(asked)
		await self.finish()
		self.assertEqual(self.messages, [later])

	async def test_pinned_after_the_preview(self) :
		self.fill(new=3)
		asked = await self.ask()
		self.messages[1].pinned = True
		await self.press(asked)
		await self.finish()
		self.assertEqual([m.pinned for m in self.messages], [True])

	async def test_only_for_who_asked(self) :
		self.fill(new=1)
		click = await self.press(await self.ask(), user=OWNER)
		self.assertIn("Only the person who ran this", click.answer)
		self.assertTrue(Queue().empty())


class TestDeleting(PurgeCase) :

	async def test_the_limit(self) :
		self.fill(new=1010)
		click = await self.purge(1000)
		self.assertEqual((len(self.messages), self.bulks), (10, [100] * 10))
		self.assertEqual(click.reports, [f"Deleted 1000 messages in <#{CHANNEL}>."])
		amount = next(p for p in PurgeCommands.purge.parameters if p.name == "amount")
		self.assertEqual((amount.min_value, amount.max_value, amount.required), (1, 1000, True))

	async def test_the_newest_go_first(self) :
		self.fill(new=5)
		oldest = self.messages[-1]
		await self.purge(4)
		self.assertEqual(self.messages, [oldest])

	async def test_old_messages_one_by_one(self) :
		self.fill(new=3, old=4)
		await self.press(await self.ask())
		self.assertEqual(len(Queue().high_priority_queue), 1)
		await Queue()._run_next()
		self.assertEqual((self.bulks, len(self.messages)), ([3], 4))
		self.assertEqual((len(Queue().high_priority_queue), len(Queue().low_priority_queue)), (0, 1))
		await self.finish()
		self.assertEqual((self.messages, len(self.singles), self.paces), ([], 4, [Purge.PACE] * 3))

	async def test_a_message_that_became_too_old(self) :
		self.fill(new=2)
		self.bulk_error = http_error(400, Purge.TOO_OLD)
		click = await self.purge()
		self.assertEqual((self.messages, len(self.singles)), ([], 2))
		self.assertIn("Deleted 2 messages", click.reports[-1])

	async def test_already_gone(self) :
		self.fill(old=3)
		asked = await self.ask()
		self.messages.pop()
		click = await self.press(asked)
		await self.finish()
		self.assertIn("Deleted 2 messages", click.reports[-1])

	async def test_discord_refuses(self) :
		self.fill(new=150, old=2)
		self.bulk_error = http_error(403)
		with self.assertLogs(level="WARNING") :
			click = await self.purge()
		self.assertIn("I had to stop: I'm missing the Manage Messages permission", click.reports[-1])
		self.assertEqual((len(self.messages), self.logged(LogCategory.MODERATION)), (152, []))


class TestLogs(PurgeCase) :

	async def test_one_entry_without_what_was_said(self) :
		self.write(SECRET)
		self.write(SECRET, days=1)
		await self.purge(text=SECRET)
		entry, = self.logged(LogCategory.MODERATION)
		self.assertIn(f"deleted **2** messages in <#{CHANNEL}>", entry.text)
		self.assertIn("with a certain text", entry.text)
		self.assertNotIn(SECRET, entry.text)

	async def test_the_message_log_gets_one_entry_for_the_old_ones(self) :
		self.fill(old=3)
		self.write("mine", BOT, days=20)
		await self.purge()
		entry, = self.logged(LogCategory.MESSAGES)
		self.assertIn("3 messages deleted at once", entry.text)
		self.assertEqual(Purge._one_by_one, set())

	async def test_other_deletions_are_logged_as_always(self) :
		await self.logs.on_raw_message_delete(SimpleNamespace(guild_id=GUILD, channel_id=CHANNEL, message_id=5,
		                                                      cached_message=None))
		self.assertEqual(len(self.logged(LogCategory.MESSAGES)), 1)

	async def test_not_when_the_server_ignores_the_channel(self) :
		self.fill(old=2)
		self.start(patch.object(LogRouter, "wants", return_value=False))
		await self.purge()
		self.assertEqual(self.logged(LogCategory.MESSAGES), [])


class TestWhoMay(PurgeCase) :

	async def test_the_scope_in_the_target_channel(self) :
		self.fill(new=1)
		self.assertIn("can't delete messages in", (await self.ask(by=MEMBER)).answer)
		StaffScopes._cache[GUILD] = (StaffScopes.Group(STAFF_ROLE, "moderator", frozenset({StaffScopes.PURGE_MESSAGES}),
		                                               frozenset({OTHER_CHANNEL})),)
		self.assertIn("can't delete messages in", (await self.ask()).answer)
		self.assertIsNotNone((await self.ask(channel=self.guild.get_channel(OTHER_CHANNEL))).view)

	async def test_a_channel_they_cannot_read(self) :
		"""The preview quotes messages, so the scope alone isn't enough."""
		self.fill(new=1)
		self.server.permit(STAFF_ROLE, manage_messages=True, view_channel=True)
		asked = await self.ask()
		self.assertIn("can't read", asked.answer)
		self.assertIsNone(asked.view)

	async def test_a_private_thread(self) :
		thread = MagicMock(spec=discord.Thread, id=5, mention="<#5>", parent_id=CHANNEL)
		thread.parent = self.channel
		thread.is_private.return_value = True
		thread.permissions_for.return_value = discord.Permissions(**READ, manage_messages=True)
		thread.fetch_member = AsyncMock(side_effect=http_error(404))
		self.assertIn("can't read", await Purge.refusal(self.user(STAFF), thread))
		thread.fetch_member = AsyncMock()
		self.assertIsNone(await Purge.refusal(self.user(STAFF), thread))

	async def test_asked_again_on_confirm(self) :
		self.fill(new=1)
		asked = await self.ask()
		self.server.permit(STAFF_ROLE, **READ)
		click = await self.press(asked)
		self.assertIn("Nothing was deleted", click.reports[-1])
		self.assertEqual((len(self.messages), Queue().empty()), (1, True))

	async def test_what_the_bot_needs(self) :
		self.fill(new=1)
		self.server.permit(BOT_ROLE, **READ)
		with patch.object(PermissionNotice, "respond", AsyncMock()) as respond :
			asked = await self.ask()
		self.assertEqual(respond.await_args.kwargs["missing"], ["manage_messages"])
		self.assertIsNone(asked.view)

	def test_part_of_the_module(self) :
		self.assertEqual(PurgeCommands.module, Modules.MODERATION)
		self.assertIsInstance(PurgeCommands.purge, app_commands.Command)


if __name__ == "__main__" :
	unittest.main()
