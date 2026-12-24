"""Tests for sticky messages (classes/utility/Sticky.py, listeners/Sticky.py, /sticky, overhaul item 13-1).

A small stand-in for Discord keeps the messages of each channel, so every test can count the copies. The clock and the
timers are the test's own. Runs against the test database, and the queue is drained by hand.
"""
import asyncio
import random
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.automation import Embeds
from classes.automation.common import Refused
from classes.automod import Engine
from classes.kernel import Modules
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Queue import Queue
from classes.moderation import Purge
from classes.utility import Sticky
from database.transactions.ServerTransactions import ServerTransactions
from database.transactions.StickyTransactions import StickyTransactions
from listeners.MessageLogs import MessageLogs
from listeners.Sticky import StickyListener
from modules.Sticky import StickyCommands
from tests.test_modules.test_counting import EngagementCase, http_error
from tests.test_modules.test_role_panels import (BOT, BOT_ROLE, CHANNEL, GUILD, MEMBER, OTHER_CHANNEL, OWNER, STAFF,
                                                 STAFF_ROLE)

MORE = (8101, 8102, 8103)
RULES = "Read the rules"


class StickyCase(EngagementCase) :

	def setUp(self) :
		super().setUp()
		self.config[Modules.get(Modules.UTILITY).key] = "ENABLED"
		Sticky.reset()
		self.addCleanup(Sticky.reset)
		self.premium = self.start(patch.object(AccessControl(), "premium", []))
		self.check = self.start(patch.object(Engine, "check", AsyncMock(return_value=SimpleNamespace(removed=False))))
		self.start(patch("modules.Sticky.log_change"))
		for channel_id in MORE :
			self.guild._add_channel(discord.TextChannel(state=self.server.state, guild=self.guild, data={
				"id" : channel_id, "name" : "more", "type" : 0, "position" : 0, "permission_overwrites" : []}))
		self.server.permit(BOT_ROLE, view_channel=True, send_messages=True, read_message_history=True, embed_links=True)
		self.server.permit(STAFF_ROLE, manage_messages=True)
		self.listener = StickyListener(self.bot)
		self.bot.guilds = [self.guild]
		self.now, self.timers, self.next_id = 1000.0, [], 7000
		self.here = {}  # channel -> message id -> message
		self.sends, self.errors = [], {}  # "send" or "delete" -> what Discord answers
		loop = SimpleNamespace(call_later=self.call_later)
		self.start(patch.object(Sticky, "asyncio", SimpleNamespace(get_running_loop=lambda : loop)))
		self.start(patch.object(Sticky, "time", SimpleNamespace(monotonic=lambda : self.now)))
		case = self

		async def send(channel, content=None, *, embed=None, view=None, silent=False, allowed_mentions) :
			case.assertEqual(allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())
			if error := case.errors.get("send") :
				raise error
			return case.put(channel.id, BOT, content, embed, view, silent)

		def partial(channel, message_id) :
			async def delete() :
				await asyncio.sleep(0)
				if error := case.errors.get("delete") :
					raise error
				if case.here.get(channel.id, {}).pop(message_id, None) is None :
					raise http_error(404)

			return SimpleNamespace(delete=delete)

		async def history(channel, *, after, limit, oldest_first) :
			for message in list(case.here.get(channel.id, {}).values())[:limit] :
				yield message

		for name, fake in (("send", send), ("get_partial_message", partial), ("history", history)) :
			self.start(patch.object(discord.TextChannel, name, fake))

	def call_later(self, wait, callback, *args) :
		timer = SimpleNamespace(at=self.now + wait, run=lambda : callback(*args), cancel=lambda : self.timers.remove(timer))
		self.timers.append(timer)
		return timer

	def put(self, channel_id, author, content, embed=None, view=None, silent=False) :
		self.next_id += 1
		message = SimpleNamespace(id=self.next_id, author=SimpleNamespace(id=author), content=content or "", at=self.now,
		                          embeds=[embed] if embed else [], view=view,
		                          flags=SimpleNamespace(suppress_notifications=silent))
		self.here.setdefault(channel_id, {})[message.id] = message
		if author == BOT :
			self.sends.append(message)
		return message

	def save(self, channel_id=CHANNEL, text=RULES, embed="", buttons="") :
		return Sticky.save(self.guild.get_channel(channel_id), text, embed, buttons)

	async def say(self, content="hi", author=MEMBER, channel_id=CHANNEL, **attributes) :
		put = self.put(channel_id, author if isinstance(author, int) else 0, content)
		self.message_id = put.id - 1
		await self.listener.on_message(self.message(content, author, self.guild.get_channel(channel_id), **attributes))

	async def later(self, seconds) :
		"""Lets the clock run, with everything that happens on the way."""
		end = self.now + seconds
		while due := [timer for timer in self.timers if timer.at <= end] :
			timer = min(due, key=lambda t : t.at)
			self.timers.remove(timer)
			self.now = max(self.now, timer.at)
			timer.run()
			await self.drain()
		self.now = end

	def copies(self, channel_id=CHANNEL) -> list[int] :
		return [message.id for message in self.here.get(channel_id, {}).values() if message.author.id == BOT]

	def at_bottom(self, channel_id=CHANNEL) -> bool :
		return self.copies(channel_id) == [max(self.here[channel_id])]

	def row(self, channel_id=CHANNEL) :
		return StickyTransactions().get(channel_id)


class TestStaying(StickyCase) :

	async def test_it_moves_to_the_bottom(self) :
		self.save()
		await self.drain()
		self.assertTrue(self.at_bottom())
		await self.later(60)
		await self.say()
		self.assertFalse(self.at_bottom())
		await self.later(Sticky.SETTLE)
		self.assertTrue(self.at_bottom())
		self.assertEqual(self.row().last_message_id, self.copies()[0])
		self.assertTrue(self.sends[-1].flags.suppress_notifications)
		await self.later(600)
		self.assertEqual(len(self.sends), 2, "nobody posted, so nothing happened")

	async def test_a_busy_channel_gets_one_repost_per_15_seconds(self) :
		self.save()
		await self.drain()
		for _ in range(300) :
			await self.say()
			await self.later(0.5)
			self.assertEqual(len(self.copies()), 1)
		await self.later(20)
		self.assertTrue(self.at_bottom())
		times = [message.at for message in self.sends]
		self.assertGreaterEqual(min(b - a for a, b in zip(times, times[1 :])), Sticky.EVERY)
		self.assertGreaterEqual(len(times), 10)

	async def test_two_messages_at_once(self) :
		self.save()
		await self.drain()
		await self.later(60)
		await asyncio.gather(*(self.say() for _ in range(5)))
		self.assertEqual(len(self.timers), 1)
		await self.later(1)
		await self.say()
		await self.later(60)
		self.assertEqual((len(self.sends), self.at_bottom()), (2, True))

	async def test_a_message_that_arrives_while_it_is_posted(self) :
		self.save()
		await self.drain()
		await self.later(60)
		await self.say()
		real, late = StickyTransactions.posted, []

		def posted(transactions, channel_id, message_id) :
			if not late :  # the listener hears of it before the bot is done
				late.append(self.put(CHANNEL, MEMBER, "late"))
				Sticky.saw(self.guild.get_channel(CHANNEL), late[0].id)
			return real(transactions, channel_id, message_id)

		with patch.object(StickyTransactions, "posted", posted) :
			await self.later(Sticky.SETTLE)
			self.assertFalse(self.at_bottom())
			await self.later(Sticky.EVERY)
		self.assertTrue(self.at_bottom())

	async def test_bots_and_removed_messages_do_not_move_it(self) :
		self.save()
		await self.drain()
		await self.later(60)
		await self.say(author=SimpleNamespace(id=99, bot=True))
		await self.say(author=SimpleNamespace(id=BOT, bot=True))
		await self.say(webhook_id=5)
		self.check.return_value = SimpleNamespace(removed=True)
		await self.say()
		await self.say(channel_id=OTHER_CHANNEL)
		self.assertEqual(self.timers, [])
		self.assertEqual(self.check.await_count, 1, "automod is only asked where it matters")

	async def test_nothing_happens_while_the_module_is_off(self) :
		self.save()
		await self.drain()
		self.config[Modules.get(Modules.UTILITY).key] = "DISABLED"
		await self.say()
		self.assertEqual(self.timers, [])

	async def test_a_queue_that_was_emptied(self) :
		self.save()
		await self.drain()
		await self.later(60)
		await self.say()
		self.timers.pop().run()
		self.close_queue()
		await self.say()
		await self.later(60)
		self.assertTrue(self.at_bottom())

	async def test_a_whole_afternoon(self) :
		"""Messages, edits, restarts and refusals at random: never two copies, and it always ends at the bottom."""
		dice = random.Random(4)
		self.save()
		for _ in range(400) :
			match dice.randrange(12) :
				case 0 :
					self.save(text=dice.choice([RULES, "Other text"]))
				case 1 :
					Sticky.reset()
					self.timers.clear()
				case 2 :
					self.errors = {dice.choice(["send", "delete"]) : http_error(dice.choice([403, 404, 429]))}
				case 3 :
					self.here[CHANNEL] = {}
				case _ :
					await self.say()
			await self.drain()
			await self.later(dice.choice([0, 1, 5, 20]))
			self.errors = {}
			self.assertLessEqual(len(self.copies()), 1)
		await self.later(30)
		await self.say()
		await self.later(30)
		self.assertTrue(self.at_bottom())


class TestTrouble(StickyCase) :

	async def test_no_second_copy_when_the_old_one_stays(self) :
		self.save()
		await self.drain()
		await self.later(60)
		self.errors["delete"] = discord.DiscordServerError(SimpleNamespace(status=500, reason=""), "")
		await self.say()
		with self.assertLogs(level="WARNING") :
			await self.later(60)
		self.assertEqual((len(self.sends), len(self.copies())), (1, 1))
		self.errors.clear()
		await self.say()
		await self.later(60)
		self.assertTrue(self.at_bottom())

	async def test_a_copy_that_was_deleted_by_hand(self) :
		self.save()
		await self.drain()
		self.here[CHANNEL].clear()
		await self.later(60)
		self.assertEqual(self.copies(), [], "it isn't put back by itself: another bot could keep deleting it")
		await self.say()
		await self.later(60)
		self.assertTrue(self.at_bottom())

	async def test_after_a_restart(self) :
		self.save()
		await self.drain()
		Sticky.reset()
		self.put(CHANNEL, MEMBER, "while the bot was away")
		self.guild.get_channel(CHANNEL).last_message_id = self.next_id
		await self.listener.on_ready()
		await self.later(Sticky.SETTLE)
		self.assertEqual((len(self.sends), self.at_bottom()), (2, True))
		self.guild.get_channel(CHANNEL).last_message_id = self.next_id
		await self.listener.on_ready()
		self.assertEqual(self.timers, [])

	async def test_a_stop_between_posting_and_saving(self) :
		self.save()
		await self.drain()
		self.here[CHANNEL].clear()
		StickyTransactions().posting(CHANNEL)
		lost = self.put(CHANNEL, BOT, RULES, silent=True).id
		other = self.put(CHANNEL, BOT, "something else").id
		Sticky.reset()
		await self.say()
		await self.later(60)
		self.assertNotIn(lost, self.here[CHANNEL])
		self.assertIn(other, self.here[CHANNEL])
		self.assertEqual(len(self.copies()), 2)
		self.assertIsNone(self.row().posting_since)

	async def test_an_answer_that_never_came(self) :
		self.save()
		await self.drain()
		await self.later(60)
		self.errors["send"] = discord.DiscordServerError(SimpleNamespace(status=502, reason=""), "")
		await self.say()
		with self.assertLogs(level="ERROR") :
			await self.later(60)
		self.assertIsNotNone(self.row().posting_since)
		self.put(CHANNEL, BOT, RULES, silent=True)  # it did arrive
		self.errors.clear()
		await self.say()
		await self.later(60)
		self.assertTrue(self.at_bottom())

	async def test_missing_permissions_are_told_and_nothing_is_deleted(self) :
		self.save()
		await self.drain()
		await self.later(60)
		self.server.permit(BOT_ROLE, view_channel=True, read_message_history=True)
		self.server.permit(GUILD, view_channel=True)
		await self.say()
		await self.later(60)
		self.assertEqual(self.notice.await_args.kwargs["missing"], ["send_messages"])
		self.assertEqual(len(self.copies()), 1)
		self.assertEqual(self.timers, [])

	async def test_its_own_deletions_are_not_logged(self) :
		self.save()
		await self.drain()
		old = self.copies()[0]
		await self.later(60)
		await self.say()
		await self.later(60)
		logs = MessageLogs(self.bot)
		with patch.object(logs, "_server") as server :
			await logs.on_raw_message_delete(SimpleNamespace(message_id=old, guild_id=GUILD, cached_message=None))
		server.assert_not_called()
		self.assertFalse(Sticky.is_own_copy(old))
		self.assertFalse(Purge.is_purged(old))

	async def test_a_deleted_channel(self) :
		self.save()
		self.save(OTHER_CHANNEL)
		await self.drain()
		await self.listener.on_guild_channel_delete(self.guild.get_channel(CHANNEL))
		self.assertIsNone(self.row())
		self.guild._remove_channel(self.guild.get_channel(OTHER_CHANNEL))
		self.assertEqual(Sticky.for_guild(self.guild), [])
		self.assertEqual(Sticky.places(), {})


class TestLimits(StickyCase) :

	async def test_free_servers_have_three(self) :
		for channel_id in (CHANNEL, *MORE[:2]) :
			self.save(channel_id)
		with self.assertRaisesRegex(Refused, "3 sticky messages") :
			self.save(MORE[2])
		self.save(text="changing one is fine")
		self.premium.append(GUILD)
		self.save(MORE[2])
		self.assertTrue(Sticky.is_active(MORE[2]))
		self.premium.clear()
		self.assertEqual([Sticky.is_active(i) for i in (CHANNEL, *MORE)], [True, True, True, False])
		self.assertIsNotNone(self.row(MORE[2]), "it stays stored")
		await self.drain()
		await self.say(channel_id=MORE[2])
		self.assertEqual(self.timers, [])
		Sticky.remove(CHANNEL)
		self.assertTrue(Sticky.is_active(MORE[2]), "there's room again")

	async def test_buttons_are_premium(self) :
		line = "Rules | https://example.com/a|b"
		with self.assertRaisesRegex(Refused, "premium") :
			self.save(buttons="Rules | https://example.com")
		self.premium.append(GUILD)
		self.save(buttons="Rules | https://example.com\n\nA | B | https://example.com/x")
		await self.drain()
		self.assertEqual([(button.label, button.url) for button in self.sends[-1].view.children],
		                 [("Rules", "https://example.com"), ("A | B", "https://example.com/x")])
		self.premium.clear()
		self.save(text="new text")
		await self.drain()
		self.assertIsNone(self.sends[-1].view)
		self.assertIn("A | B | https://example.com/x", Sticky.show_buttons(self.row()), "they stay stored")
		for bad in (line, "https://example.com", "x | http://example.com", "x | javascript:a", "x" * 81 + "|https://a.b",
		            "x | https://a b.c", "\n".join(["x | https://a.b"] * 6)) :
			with self.subTest(bad), self.assertRaises(Refused) :
				Sticky.read_buttons(bad)

	async def test_a_saved_embed(self) :
		row = Embeds.create(GUILD, "rules", {"title" : "Rules of {server}"}, OWNER)
		self.save(text="", embed="rules")
		await self.drain()
		self.assertEqual(self.sends[-1].embeds[0].title, "Rules of Test")
		with self.assertRaisesRegex(Embeds.InUse, f"sticky messages: `channel {CHANNEL}`") :
			Embeds.delete(GUILD, row.id)
		with self.assertRaises(Refused) :
			self.save(text="", embed="nope")
		with self.assertRaises(Refused) :
			self.save(text=" ")

	async def test_the_server_goes_with_its_messages(self) :
		self.save()
		ServerTransactions().delete_permanent(GUILD)
		self.assertIsNone(self.row())


class TestCommands(StickyCase) :

	def setUp(self) :
		super().setUp()
		self.cog = StickyCommands(self.bot)

	async def run_set(self, user=STAFF, channel=None, **values) :
		click = self.click(user)
		click.response.send_modal = AsyncMock()
		await self.cog.set_message.callback(self.cog, click, channel)
		if not click.response.send_modal.await_args :
			return click
		form = click.response.send_modal.await_args.args[0]
		self.form = form
		for name, value in values.items() :
			getattr(form, name)._value = value
		answer = self.click(user)
		answer.response.send_message = AsyncMock()
		await form.on_submit(answer)
		return answer.response.send_message.await_args

	async def test_set_change_and_remove(self) :
		said = await self.run_set(text=RULES)
		self.assertIn("I'll post it in a moment", said.args[0])
		await self.drain()
		await self.run_set(text="New rules")
		self.assertEqual(self.form.text.default, RULES)
		await self.drain()
		self.assertEqual([self.here[CHANNEL][i].content for i in self.copies()], ["New rules"])
		click = self.click(STAFF)
		await self.cog.remove.callback(self.cog, click, None)
		self.assertIn("is removed", click.answer)
		await self.drain()
		self.assertEqual((self.copies(), self.row()), ([], None))
		click = self.click(STAFF)
		await self.cog.remove.callback(self.cog, click, None)
		self.assertIn("There is no sticky message", click.answer)

	async def test_removed_while_a_repost_is_on_its_way(self) :
		self.save()
		await self.drain()
		await self.later(60)
		await self.say()
		real = StickyTransactions.posting

		def posting(transactions, channel_id) :
			worked = real(transactions, channel_id)
			Sticky.delete_copy(self.guild.get_channel(channel_id), Sticky.remove(channel_id))
			return worked

		with patch.object(StickyTransactions, "posting", posting) :
			await self.later(60)
		self.assertEqual(self.copies(), [])

	async def test_refused_answers_can_be_corrected(self) :
		said = await self.run_set(text="")
		self.assertIn("❌", said.args[0])
		again = MagicMock()
		again.response.send_modal = AsyncMock()
		await said.kwargs["view"].again.callback(again)
		self.assertIsNot(again.response.send_modal.await_args.args[0], self.form)

	async def test_the_channel_that_is_changed_counts(self) :
		self.guild.get_channel(OTHER_CHANNEL)._fill_overwrites({"permission_overwrites" : [
			{"id" : STAFF_ROLE, "type" : 0, "allow" : "0", "deny" : str(discord.Permissions(manage_messages=True).value)}]})
		other = self.guild.get_channel(OTHER_CHANNEL)
		self.assertIn("You can't set up", (await self.run_set(channel=other)).answer)
		self.save(OTHER_CHANNEL)
		click = self.click(STAFF)
		await self.cog.remove.callback(self.cog, click, other)
		self.assertIn("You can't remove", click.answer)
		self.assertIsNotNone(self.row(OTHER_CHANNEL))
		click = self.click(STAFF)
		await self.cog.list_messages.callback(self.cog, click)
		self.assertNotIn(str(OTHER_CHANNEL), click.answer)

	async def test_the_list(self) :
		self.premium.append(GUILD)
		for channel_id in (CHANNEL, *MORE) :
			self.save(channel_id, "**@everyone** " + "x" * 200)
		self.premium.clear()
		click = self.click(OWNER)
		await self.cog.list_messages.callback(self.cog, click)
		lines = click.answer.strip().splitlines()
		self.assertEqual([("paused" in line) for line in lines], [False, False, False, True])
		self.assertTrue(all(len(line) < 200 for line in lines))


class TestStorage(StickyCase) :

	def test_posting_is_remembered(self) :
		self.save()
		self.assertTrue(StickyTransactions().posting(CHANNEL))
		self.assertLess(abs((datetime.now(timezone.utc) - self.row().posting_since).total_seconds()), 60)
		self.assertTrue(StickyTransactions().posted(CHANNEL, 5))
		self.assertEqual((self.row().last_message_id, self.row().posting_since), (5, None))
		self.assertFalse(StickyTransactions().posted(OTHER_CHANNEL, 5))
		self.assertEqual(Queue().high_priority_queue[0].__name__, "_post")


if __name__ == "__main__" :
	unittest.main()
