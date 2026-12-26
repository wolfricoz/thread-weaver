"""Tests for AFK (classes/utility/Afk.py, listeners/Afk.py, /afk, overhaul item 13-6).

Mentions get a reply, the next message ends it and lists what was missed, and ordinary messages never reach the
database. Runs against the test database; Discord is stubbed and the queue is drained by hand.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue, describe_task
from classes.support import RetentionPolicy
from classes.utility import Afk
from database.database import create_bot_database, drop_bot_database
from database.transactions.AfkTransactions import AfkTransactions
from database.transactions.ServerTransactions import ServerTransactions
from listeners.Afk import AfkListener
from modules.Afk import AfkCommands

GUILD, OTHER, OWNER = 1601, 1602, 1
AWAY, FRIEND, STAFF_ONLY = 10, 11, 12
CHANNEL, CHANNEL_2 = 1611, 1612
MODULE = Modules.get(Modules.UTILITY).key


class AfkTestCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		for guild in (GUILD, OTHER) :
			ServerTransactions().add(guild, "owner", "Server", 1, "")
		Queue().clear()
		self.config = {MODULE : "ENABLED"}
		settings = patch.dict(ConfigData().data, {str(GUILD) : self.config, str(OTHER) : {MODULE : "ENABLED"}})
		settings.start()
		self.addCleanup(settings.stop)
		Afk.load()
		self.guild = self.make_guild(GUILD)
		self.away, self.friend = self.member(AWAY), self.member(FRIEND)
		self.channel = self.make_channel(CHANNEL)
		self.listener = AfkListener(None)
		self.message_id = 5000

	def tearDown(self) :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		Afk._away.clear()
		drop_bot_database()

	def make_guild(self, guild_id) :
		me = SimpleNamespace(guild_permissions=discord.Permissions(manage_nicknames=True), top_role=5)
		guild = SimpleNamespace(id=guild_id, me=me, owner_id=OWNER, members={})
		guild.fetch_member = AsyncMock(side_effect=lambda user_id : guild.members[user_id])
		return guild

	def member(self, user_id, nick=None, name="Sam", guild=None, top_role=1) :
		guild = guild or self.guild
		member = MagicMock(spec=discord.Member, id=user_id, nick=nick, global_name=name, bot=False, guild=guild, top_role=top_role)
		member.name, member.display_name = "sam123", nick or name

		async def edit(nick, reason=None) :
			member.nick, member.display_name = nick, nick or name

		member.edit = AsyncMock(side_effect=edit)
		guild.members[user_id] = member
		return member

	def make_channel(self, channel_id, bot=None, hidden_from=(), spec=discord.TextChannel) :
		allowed = discord.Permissions(view_channel=True, send_messages=True, send_messages_in_threads=True)
		channel = MagicMock(spec=spec, id=channel_id)
		channel.guild = self.guild
		channel.permissions_for = lambda who : (allowed if bot is None else bot) if who is self.guild.me else \
			discord.Permissions.none() if who.id in hidden_from else allowed
		channel.send = AsyncMock()
		return channel

	async def say(self, author, *mentions, channel=None, guild=None, **changes) :
		self.message_id += 1
		message = MagicMock(spec=discord.Message, id=self.message_id, author=author, guild=guild or self.guild,
		                    channel=channel or self.channel, mentions=list(mentions), webhook_id=None, **changes)
		message.is_system.return_value = changes.get("system", False)
		await self.listener.on_message(message)
		return message.id

	async def posted(self, channel=None) :
		"""What the bot posts now, in one channel."""
		send = (channel or self.channel).send
		send.reset_mock()
		while not Queue().empty() :
			await Queue().start()
		for call in send.call_args_list :
			self.assertEqual(call.kwargs["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())
		return [call.args[0] for call in send.call_args_list]

	def rows(self) :
		return {(row.server_id, row.user_id) : row for row in AfkTransactions().all()}


class TestReply(AfkTestCase) :

	async def test_a_mention_gets_the_message(self) :
		Afk.set_away(self.away, "Back  at\nnine")
		await self.say(self.friend, self.away)
		text, = await self.posted()
		self.assertIn(f"<@{AWAY}> went AFK <t:", text)
		self.assertTrue(text.endswith(": Back at nine"))
		self.assertTrue(self.channel.send.call_args.kwargs["suppress_embeds"])
		await self.say(self.friend, self.member(13))
		self.assertEqual(await self.posted(), [])

	async def test_at_most_once_per_channel_every_few_minutes(self) :
		Afk.set_away(self.away)
		second = self.make_channel(CHANNEL_2)
		with patch.object(Afk.time, "monotonic", return_value=50) as clock :
			for _ in range(5) :
				await self.say(self.friend, self.away)
			self.assertEqual(len(await self.posted()), 1)
			await self.say(self.friend, self.away, channel=second)
			self.assertEqual(len(await self.posted(second)), 1)
			Afk.set_away(self.away, "new text")
			clock.return_value += Afk.REPLY_EVERY - 1
			await self.say(self.friend, self.away)
			self.assertEqual(await self.posted(), [], "changing the message doesn't allow another reply")
			clock.return_value += 1
			await self.say(self.friend, self.away)
			self.assertEqual(len(await self.posted()), 1)

	async def test_several_members_in_one_message(self) :
		members = [self.member(100 + i) for i in range(Afk.MAX_NAMED + 2)]
		for member in members :
			Afk.set_away(member, "x" * Afk.MAX_MESSAGE)
		await self.say(self.friend, *members)
		text, = await self.posted()
		self.assertEqual(len(text.splitlines()), Afk.MAX_NAMED)
		self.assertLessEqual(len(text), 2000)
		await self.say(self.friend, *members)
		self.assertEqual(len((await self.posted())[0].splitlines()), 2, "the ones that weren't named yet")

	async def test_member_text_cant_ping_or_hide_a_link(self) :
		Afk.set_away(self.away, "@everyone [bank](https://a.b)")
		await self.say(self.friend, self.away)
		text, = await self.posted()  # which checks allowed_mentions
		self.assertNotIn("](", text)

	async def test_quiet_where_the_bot_cant_or_shouldnt_post(self) :
		Afk.set_away(self.away)
		muted = self.make_channel(CHANNEL_2, bot=discord.Permissions(view_channel=True))
		await self.say(self.friend, self.away, channel=muted)
		self.assertTrue(Queue().empty())
		thread = self.make_channel(CHANNEL_2, bot=discord.Permissions(view_channel=True, send_messages=True), spec=discord.Thread)
		await self.say(self.friend, self.away, channel=thread)
		thread.permissions_for = MagicMock(side_effect=discord.ClientException("no parent"))
		await self.say(self.friend, self.away, channel=thread)
		self.assertTrue(Queue().empty())
		self.config["IGNORED_CHANNELS"] = str(CHANNEL)
		await self.say(self.friend, self.away)
		self.assertTrue(Queue().empty())
		self.assertEqual(Afk.get(GUILD, AWAY).replied, {})

	async def test_back_before_the_reply_was_sent(self) :
		Afk.set_away(self.away, "gone")
		await self.say(self.friend, self.away)
		Afk.forget(GUILD, AWAY)
		self.assertEqual(await self.posted(), [])

	async def test_the_text_stays_out_of_the_logs(self) :
		Afk.set_away(self.away, "my secret")
		await self.say(self.friend, self.away)
		self.assertNotIn("my secret", " ".join(describe_task(t, include_args=True) for t in Queue().get_queue_items()))
		self.assertNotIn("my secret", repr(Afk.get(GUILD, AWAY)))
		await self.posted()

	async def test_bots_webhooks_system_messages_and_dms(self) :
		Afk.set_away(self.away)
		bot = self.member(14)
		bot.bot = True
		await self.say(bot, self.away)
		await self.say(self.away, system=True)
		message = MagicMock(guild=None)
		await self.listener.on_message(message)
		message = MagicMock(guild=self.guild, author=self.friend, webhook_id=1, mentions=[self.away])
		await self.listener.on_message(message)
		self.assertTrue(Queue().empty())
		self.assertEqual(Afk.get(GUILD, AWAY).missed, [])


class TestBack(AfkTestCase) :

	async def test_the_next_message_ends_it_and_lists_what_was_missed(self) :
		Afk.set_away(self.away)
		first = await self.say(self.friend, self.away)
		second = await self.say(self.friend, self.away, channel=self.make_channel(CHANNEL_2))
		await self.posted()
		await self.say(self.away)
		text, = await self.posted()
		self.assertIn("Welcome back", text)
		self.assertEqual(text.splitlines()[1 :], [f"https://discord.com/channels/{GUILD}/{CHANNEL}/{first}",
		                                          f"https://discord.com/channels/{GUILD}/{CHANNEL_2}/{second}"])
		self.assertEqual(self.channel.send.call_args.kwargs["delete_after"], Afk.WELCOME_SECONDS)
		self.assertEqual(self.rows(), {})
		await self.say(self.away)
		await self.say(self.friend, self.away)
		self.assertEqual(await self.posted(), [])

	async def test_twenty_links_fit_in_one_message(self) :
		Afk.set_away(self.away)
		big = 2 ** 64 - 100
		self.message_id = big
		with patch.object(AfkTransactions, "set_missed") as write :
			for _ in range(Afk.MAX_MISSED + 5) :
				await self.say(self.friend, self.away, channel=self.make_channel(big))
			self.assertEqual(write.call_count, Afk.MAX_MISSED)
		place = SimpleNamespace(send=AsyncMock())
		missed = Afk.get(GUILD, AWAY).missed
		self.assertEqual(missed[0], (big, big + 1))
		await Afk._say_back(place, big, big, missed)
		text = place.send.call_args.args[0]
		self.assertEqual(text.count("https://"), 20)
		self.assertIn("Your first 20 mentions", text)
		self.assertLessEqual(len(text), 2000)

	async def test_a_channel_they_cant_see_isnt_listed(self) :
		Afk.set_away(self.away)
		await self.say(self.friend, self.away, channel=self.make_channel(STAFF_ONLY, hidden_from=[AWAY]))
		self.assertEqual(Afk.get(GUILD, AWAY).missed, [])

	async def test_back_in_a_channel_where_the_bot_cant_post(self) :
		Afk.set_away(self.away)
		await self.say(self.away, channel=self.make_channel(CHANNEL_2, bot=discord.Permissions.none()))
		self.assertTrue(Queue().empty())
		self.assertEqual(self.rows(), {})

	async def test_leaving_the_server(self) :
		Afk.set_away(self.away)
		Afk.set_away(self.friend)
		elsewhere = self.member(AWAY, guild=self.make_guild(OTHER))
		Afk.set_away(elsewhere)
		await self.listener.on_raw_member_remove(SimpleNamespace(guild_id=GUILD, user=self.away))
		self.assertEqual(set(self.rows()), {(GUILD, FRIEND), (OTHER, AWAY)})
		await self.listener.on_guild_remove(self.guild)
		self.assertEqual(set(self.rows()), {(OTHER, AWAY)})
		self.assertIsNone(Afk.get(GUILD, FRIEND))
		await self.listener.on_guild_remove(self.guild)


class TestState(AfkTestCase) :

	async def test_ordinary_messages_dont_reach_the_database(self) :
		Afk.set_away(self.away)
		with patch("database.transactions.DatabaseTransactions.DatabaseTransactions.createsession",
		           side_effect=AssertionError("a query")) as session :
			await self.say(self.friend)
			await self.say(self.friend, self.member(13))
			elsewhere = self.make_guild(OTHER)
			await self.say(self.member(AWAY, guild=elsewhere), guild=elsewhere)
			# Settings nobody read yet aren't in memory either, so a server without AFK members mustn't ask for them.
			ConfigData().data.pop(str(OTHER))
			await self.say(self.friend, guild=elsewhere)
			session.assert_not_called()

	async def test_survives_a_restart(self) :
		self.config["AFK_NICKNAME"] = "ENABLED"
		Afk.set_away(self.away, "zzz")
		link = await self.say(self.friend, self.away)
		await self.posted()
		since = Afk.get(GUILD, AWAY).since
		Afk._away.clear()
		await self.listener.cog_load()
		away = Afk.get(GUILD, AWAY)
		self.assertEqual((away.message, away.since, away.missed, away.nickname_changed), ("zzz", since, [(CHANNEL, link)], True))
		await self.say(self.away)
		self.assertIn(str(link), (await self.posted())[0])
		self.assertIsNone(self.away.nick)

	async def test_changing_the_message_keeps_the_rest(self) :
		Afk.set_away(self.away, "one")
		since = Afk.get(GUILD, AWAY).since
		await self.say(self.friend, self.away)
		Afk.set_away(self.away, "two")
		row = self.rows()[(GUILD, AWAY)]
		self.assertEqual((row.message, row.since), ("two", since))
		self.assertIn(str(CHANNEL), row.missed)

	async def test_module_off(self) :
		Afk.set_away(self.away)
		self.config[MODULE] = "DISABLED"
		await self.say(self.friend, self.away)
		await self.say(self.away)
		self.assertTrue(Queue().empty())
		self.assertIsNotNone(Afk.get(GUILD, AWAY))

	async def test_a_failed_save_changes_nothing(self) :
		ServerTransactions().delete_permanent(GUILD)  # the row then has no server to belong to
		with self.assertRaises(SQLAlchemyError) as failed :
			Afk.set_away(self.away, "my secret")
		self.assertNotIn("my secret", str(failed.exception), "errors are logged")
		self.assertIsNone(Afk.get(GUILD, AWAY))


class TestNickname(AfkTestCase) :

	def setUp(self) :
		super().setUp()
		self.config["AFK_NICKNAME"] = "ENABLED"

	async def there_and_back(self, member) :
		"""The nickname while away, and once back."""
		Afk.set_away(member)
		await self.posted()
		while_away = member.nick
		await self.say(member)
		await self.posted()
		return while_away, member.nick

	async def test_comes_and_goes(self) :
		self.assertEqual(await self.there_and_back(self.away), ("[AFK] Sam", None))
		self.assertEqual(await self.there_and_back(self.member(20, nick="Sammy")), ("[AFK] Sammy", "Sammy"))

	async def test_off_by_default(self) :
		del self.config["AFK_NICKNAME"]
		await self.there_and_back(self.away)
		self.away.edit.assert_not_awaited()

	async def test_skipped_when_it_cant_be_changed(self) :
		self.guild.members.clear()
		members = [self.member(OWNER), self.member(21, top_role=5), self.member(22, nick="x" * 27), self.member(23, nick="[AFK] me")]
		for member in members :
			await self.there_and_back(member)
			member.edit.assert_not_awaited()
		self.guild.me.guild_permissions = discord.Permissions.none()
		await self.there_and_back(self.away)
		self.away.edit.assert_not_awaited()
		self.guild.fetch_member.assert_not_awaited()

	async def test_discord_refuses(self) :
		self.away.edit.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		await self.there_and_back(self.away)
		self.assertEqual(self.rows(), {})

	async def test_a_nickname_changed_meanwhile_stays(self) :
		Afk.set_away(self.away)
		await self.posted()
		self.away.nick = "New name"
		await self.say(self.away)
		await self.posted()
		self.assertEqual(self.away.nick, "New name")

	async def test_back_before_it_was_added(self) :
		Afk.set_away(self.away)
		await self.say(self.away)
		await self.posted()
		self.away.edit.assert_not_awaited()

	async def test_new_message_and_setting_switched_off_while_away(self) :
		Afk.set_away(self.away)
		await self.posted()
		Afk.set_away(self.away, "again")
		await self.posted()
		self.assertEqual(self.away.edit.await_count, 1)
		self.config["AFK_NICKNAME"] = "DISABLED"
		Afk.set_away(self.away, "and again")
		await self.say(self.away)
		await self.posted()
		self.assertIsNone(self.away.nick)


class TestExpiry(AfkTestCase) :
	"""An AFK status ends 30 days after it was set, and the nickname goes back as it does when they return."""

	def setUp(self) :
		super().setUp()
		self.config["AFK_NICKNAME"] = "ENABLED"
		self.guild.unavailable = False
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None)
		purges = patch.dict(RetentionPolicy._purges)
		purges.start()
		self.addCleanup(purges.stop)

	async def gone_for(self, member, **ago) -> None :
		"""AFK since then, and the bot started again after that."""
		Afk.set_away(member, "Holiday")
		await self.posted()
		row = self.rows()[(member.guild.id, member.id)]
		row.since = datetime.now(timezone.utc) - timedelta(**ago)
		AfkTransactions().save(row)
		self.listener = AfkListener(self.bot)
		await self.listener.cog_load()

	@staticmethod
	def purge() -> int :
		purge = next(p for p in RetentionPolicy.registered() if p.name == "AFK statuses")
		return purge.run(purge.days)

	async def test_after_30_days(self) :
		await self.gone_for(self.away, days=30, minutes=5)
		self.assertEqual(self.away.nick, "[AFK] Sam")
		self.assertEqual(self.purge(), 1)
		self.assertEqual(await self.posted(), [], "nothing is posted")
		self.assertIsNone(self.away.nick)
		self.assertEqual((self.rows(), Afk.get(GUILD, AWAY)), ({}, None))
		self.assertEqual(self.purge(), 0)

	async def test_not_before(self) :
		await self.gone_for(self.away, days=29, hours=23)
		self.assertEqual((self.purge(), len(self.rows()), self.away.nick), (0, 1, "[AFK] Sam"))

	async def test_without_a_changed_nickname_or_a_server(self) :
		self.config["AFK_NICKNAME"] = "DISABLED"
		await self.gone_for(self.away, days=31)
		self.assertEqual((self.purge(), self.rows()), (1, {}))
		self.away.edit.assert_not_awaited()
		self.config["AFK_NICKNAME"] = "ENABLED"
		await self.gone_for(self.away, days=31)
		self.bot.get_guild = lambda i : None
		self.assertEqual((self.purge(), self.rows()), (1, {}))

	async def test_an_outage_or_a_restart_halfway_is_tried_again(self) :
		await self.gone_for(self.away, days=31)
		self.guild.unavailable = True
		self.assertEqual((self.purge(), len(self.rows())), (0, 1))
		self.guild.unavailable = False
		self.guild.fetch_member.side_effect = discord.DiscordServerError(MagicMock(status=503), "down")
		self.purge()
		await self.posted()
		self.assertEqual(len(self.rows()), 1)
		self.guild.fetch_member.side_effect = lambda user_id : self.away
		self.purge()
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()  # a restart, before the queue got to it
		await self.listener.cog_load()
		self.purge()
		await self.posted()
		self.assertEqual((self.rows(), self.away.nick), ({}, None))

	async def test_a_nickname_that_cant_be_put_back_doesnt_keep_the_status(self) :
		await self.gone_for(self.away, days=31)
		self.away.edit.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		self.purge()
		await self.posted()
		self.assertEqual(self.rows(), {})

	async def test_back_before_the_queue_got_to_it(self) :
		await self.gone_for(self.away, days=31)
		self.purge()
		await self.say(self.away)
		Afk.set_away(self.away, "Again")
		await self.posted()
		self.assertEqual(Afk.get(GUILD, AWAY).message, "Again")


class TestCommand(AfkTestCase) :

	async def test_afk(self) :
		inter = MagicMock(guild=self.guild, user=self.away)
		inter.response.send_message = AsyncMock()
		await AfkCommands.afk.callback(AfkCommands(None), inter, "lunch")
		self.assertTrue(inter.response.send_message.call_args.kwargs["ephemeral"])
		self.assertEqual(self.rows()[(GUILD, AWAY)].message, "lunch")
		await AfkCommands.afk.callback(AfkCommands(None), inter)
		self.assertEqual(Afk.get(GUILD, AWAY).message, "")
		self.assertEqual(AfkCommands.afk._params["message"].max_value, Afk.MAX_MESSAGE)
		self.assertFalse(AfkCommands.afk._params["message"].required)

	async def test_refused_while_the_module_is_off(self) :
		self.config[MODULE] = "DISABLED"
		with self.assertRaises(Modules.ModuleDisabled) :
			await AfkCommands(None).interaction_check(MagicMock(guild=self.guild))


if __name__ == "__main__" :
	unittest.main()
