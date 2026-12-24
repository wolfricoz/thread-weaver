"""Tests for moderation and server events in the logs (classes/logging/AuditLogs.py, overhaul item 04-4).

Each audit log entry gives one log entry, with who did it; what the bot did itself isn't logged twice; the ignore lists
count; and nothing from inside a channel reaches a log that more people can read. Entries are discord.py's own.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from discord import AuditLogAction as Action

from classes.automod import Engine
from classes.logging import AuditLogs, entries
from classes.logging.AuditLogs import Place, everyone_sees
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target
from data.enums.Cases import CaseSource, CaseType
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_log_router as base
from tests.test_modules.test_member_logs import HELPER, LATER, MemberLogCase, MOD, VIP

BOT, PLACE, THREAD, HIDDEN = 1, 7301, 7302, 7303
VIEW = AuditLogs.VIEW
EVERYONE = Target(ROLE, base.GUILD)
CLOSED = {EVERYONE : Override(deny=VIEW)}


def change(key, old=None, new=None) -> dict :
	return {"key" : key} | ({"old_value" : old} if old is not None else {}) | ({"new_value" : new} if new is not None else {})


def raw(overrides) -> list :
	return [SimpleNamespace(id=target.id, type=target.kind, allow=override.allow, deny=override.deny)
	        for target, override in overrides.items()]


class AuditLogCase(MemberLogCase) :

	def setUp(self) :
		super().setUp()
		AuditLogs.reset()
		self.addCleanup(AuditLogs.reset)
		settle = patch.object(AuditLogs, "SETTLE", 0.02)
		settle.start()
		self.addCleanup(settle.stop)
		self.server.id = base.GUILD
		everyone = discord.Role(guild=self.server, state=self.state, data={
			"id" : str(base.GUILD), "name" : "@everyone", "position" : 0, "permissions" : str(VIEW)})
		self.server.default_role = everyone
		self.server.roles = [everyone, self.server.get_role(HELPER), self.server.get_role(VIP)]
		self.server.get_channel.side_effect = lambda i : self.channels.get(i)
		self.server.fetch_channel = AsyncMock(side_effect=base.http_error(discord.NotFound, 404))
		self.state.get_emoji.return_value = self.state.get_sticker.return_value = None
		self.server.get_thread.side_effect = lambda i : self.channels.get(i)
		for channel_id, name in ((base.DEFAULT, "log"), (base.OWN, "mod-log"), (PLACE, "general")) :
			self.place(channel_id, name)
		self.place(HIDDEN, "secret-plans", CLOSED)

	def place(self, channel_id, name, overrides=None, category_id=None) :
		channel = self.channel(channel_id)
		channel.name, channel.category_id, channel._overwrites = name, category_id, raw(overrides or {})
		return channel

	def thread(self, parent_id=PLACE, name="my question", private=False) :
		thread = discord.Thread.__new__(discord.Thread)
		thread.guild, thread.id, thread.parent_id, thread.name = self.server, THREAD, parent_id, name
		thread._type = discord.ChannelType.private_thread if private else discord.ChannelType.public_thread
		self.channels[THREAD] = thread
		return thread

	async def log(self, action, *changes, target=PLACE, channel=base.DEFAULT, options=None, wait=0.0, **kwargs) -> list[str] :
		"""The lines that one audit log entry adds to a log channel."""
		already = len(self.sent(channel))
		entry = self.entry(action, *changes, target=target, **kwargs)
		if options :
			entry._from_data({"id" : "1", "action_type" : action.value, "target_id" : str(target), "options" : options,
			                  "user_id" : str(kwargs.get("by", MOD)), "reason" : kwargs.get("reason"), "changes" : list(changes)})
		AuditLogs.on_entry(entry)
		await asyncio.sleep(wait)
		await self.drain()
		return "\n".join(self.sent(channel)[already :]).splitlines()


class TestEvents(AuditLogCase) :

	async def test_every_kind_gives_one_entry_with_who_did_it(self) :
		self.server.get_role.side_effect = lambda i : None
		named = change("name", new="new one")
		was = change("name", old="old one")
		both = change("name", "old one", "new one")
		allow = str(discord.Permissions(send_messages=True).value)
		for action, target, changes, options, expected in (
			(Action.channel_create, PLACE, [named], None, "**Channel made**: <#7301> (**new one**)"),
			(Action.channel_update, PLACE, [both], None, "**Channel changed**: <#7301> (**new one**)"),
			(Action.channel_delete, PLACE, [was], None, "**Channel deleted**: **old one**"),
			(Action.overwrite_create, PLACE, [change("allow", new=allow)], {"id" : str(HELPER), "type" : "0", "role_name" : "x"},
			 "**Channel permissions changed** in <#7301> for <@&7201>"),
			(Action.overwrite_update, PLACE, [change("deny", "0", allow)], {"id" : str(MOD), "type" : "1"},
			 "**Channel permissions changed** in <#7301> for <@7102>"),
			(Action.overwrite_delete, PLACE, [change("deny", allow)], {"id" : str(HELPER), "type" : "0", "role_name" : "x"},
			 "**Channel permissions changed** in <#7301> for <@&7201>"),
			(Action.role_create, VIP, [named], None, "**Role made**: <@&7202> (**new one**)"),
			(Action.role_update, VIP, [both], None, "**Role changed**: <@&7202> (**new one**)"),
			(Action.role_delete, VIP, [was], None, "**Role deleted**: **old one**"),
			(Action.guild_update, base.GUILD, [both], None, "**Server settings changed**"),
			(Action.emoji_create, 5, [named], None, "**Emoji made**: **new one**"),
			(Action.emoji_update, 5, [both], None, "**Emoji changed**: **new one**"),
			(Action.emoji_delete, 5, [was], None, "**Emoji deleted**: **old one**"),
			(Action.sticker_create, 5, [named], None, "**Sticker made**: **new one**"),
			(Action.sticker_update, 5, [both], None, "**Sticker changed**: **new one**"),
			(Action.sticker_delete, 5, [was], None, "**Sticker deleted**: **old one**"),
			(Action.webhook_create, 5, [named, change("channel_id", new=str(PLACE))], None,
			 "**Webhook made**: **new one** in <#7301>"),
			(Action.webhook_update, 5, [change("channel_id", str(HIDDEN), str(PLACE)), both], None,
			 "**Webhook changed**: **new one** in <#7301>"),
			(Action.webhook_delete, 5, [was, change("channel_id", old=str(PLACE))], None,
			 "**Webhook deleted**: **old one** in <#7301>"),
			(Action.unban, 7999, [], None, "<@7999> **was unbanned**"),
			(Action.member_prune, 0, [], {"delete_member_days" : "7", "members_removed" : "12"}, "**12 inactive member(s) removed**"),
			(Action.kick, 7101, [], None, "<@7101> **was kicked**"),
			(Action.ban, 7101, [], None, "<@7101> **was banned**"),
		) :
			with self.subTest(action.name) :
				first, *rest = await self.log(action, *changes, target=target, options=options, reason="because")
				self.assertIn(expected, first)
				self.assertTrue(first.endswith(f" by <@{MOD}> (mod). Reason: because"), first)
				self.assertTrue(all(line.startswith("-# ") for line in rest), rest)

	async def test_threads(self) :
		self.thread()
		first, = await self.log(Action.thread_create, change("name", new="my question"), target=THREAD)
		self.assertIn(f"**Thread made**: <#{THREAD}> (**my question**) in <#{PLACE}> by <@{MOD}>", first)
		_, line = await self.log(Action.thread_update, change("locked", False, True), target=THREAD)
		self.assertEqual(line, "-# locked: off → on")
		first, = await self.log(Action.thread_delete, change("name", old="my question"), target=THREAD)
		self.assertIn(f"**Thread deleted**: **my question** in <#{PLACE}>", first)

	async def test_what_changed(self) :
		_, *lines = await self.log(Action.channel_update, change("topic", "*old*\nx"), change("nsfw", False, True),
		                           change("rate_limit_per_user", 0, 30), change("position", 1, 2))
		self.assertEqual(lines, ["-# topic: “\\*old\\* x” → none", "-# age-restricted: off → on", "-# slowmode (seconds): 0 → 30"])
		old, new = discord.Permissions(manage_webhooks=True), discord.Permissions(manage_guild=True)
		_, *lines = await self.log(Action.role_update, change("permissions", str(old.value), str(new.value)), target=VIP)
		self.assertEqual(lines, ["-# Got: Manage Server", "-# Lost: Manage Webhooks"])
		send = str(discord.Permissions(send_messages=True).value)
		_, *lines = await self.log(Action.overwrite_update, change("allow", send, "0"), change("deny", "0", send),
		                           options={"id" : str(HELPER), "type" : "0"})
		self.assertEqual(lines, ["-# Denied: Send Messages"])
		_, *lines = await self.log(Action.overwrite_update, change("allow", send, "0"), options={"id" : str(HELPER), "type" : "0"})
		self.assertEqual(lines, ["-# Back to neutral: Send Messages"])
		_, line = await self.log(Action.guild_update, change("icon_hash", "a", "b"), target=base.GUILD)
		self.assertEqual(line, "-# icon: changed")

	async def test_reordering_and_other_kinds_are_not_logged(self) :
		self.assertEqual(await self.log(Action.role_update, change("position", 1, 2), target=VIP), [])
		for action in (Action.invite_create, Action.message_delete, Action.member_role_update, Action.bot_add) :
			options = {"channel_id" : str(PLACE), "count" : "1"} if action == Action.message_delete else None
			self.assertEqual(await self.log(action, target=7101, options=options), [])

	async def test_each_log_has_its_channel(self) :
		self.set(ConfigMapping.AUTOMOD_LOG, base.OWN)
		self.assertEqual(len(await self.log(Action.unban, target=7999, channel=base.OWN)), 1)
		self.assertEqual(self.sent(base.DEFAULT), [])

	async def test_the_module_switch_and_the_ignore_lists(self) :
		self.set(ConfigMapping.LOG_IGNORED_CHANNELS, PLACE)
		self.assertEqual(await self.log(Action.channel_update, change("name", "a", "b")), [])
		self.thread()
		self.assertEqual(await self.log(Action.thread_create, target=THREAD), [], "its channel is ignored")
		self.set(ConfigMapping.LOG_IGNORED_USERS, MOD)
		self.assertEqual(await self.log(Action.role_delete, change("name", "a"), target=VIP), [])
		self.assertEqual(await self.log(Action.ban, target=7999), [])
		self.assertEqual(len(await self.log(Action.ban, target=7999, by=7998)), 1)
		self.switch(False)
		self.assertEqual(await self.log(Action.ban, target=7999, by=7998), [])


class TestOnce(AuditLogCase) :

	async def test_what_the_bot_did_is_logged_by_its_features(self) :
		for action, options in ((Action.kick, None), (Action.guild_update, None),
		                        (Action.overwrite_update, {"id" : str(HELPER), "type" : "0"})) :
			self.assertEqual(await self.log(action, change("name", "a", "b"), by=BOT, options=options), [])

	async def test_a_post_the_bot_deleted(self) :
		thread = self.thread()
		text = await self.log(Action.thread_delete, change("name", old="old post"), target=THREAD, by=BOT, reason="Too old")
		self.assertIn(f"by <@{BOT}>. Reason: Too old", text[0])
		message = SimpleNamespace(id=THREAD, channel=thread, edited_at=None, guild=self.server)
		with patch.object(discord.Thread, "delete", AsyncMock()) :
			self.assertTrue(await Engine._delete(message))
		self.assertEqual(await self.log(Action.thread_delete, target=THREAD, by=BOT), [], "automod logs the hit")

	async def test_of_the_bots_thread_changes_only_closing_and_locking(self) :
		self.thread()
		for key, old, new, lines in (("archived", True, False, 0), ("archived", False, True, 2), ("locked", False, True, 2),
		                             ("name", "a", "b", 0)) :
			self.assertEqual(len(await self.log(Action.thread_update, change(key, old, new), target=THREAD, by=BOT)), lines)

	async def test_a_kick_is_one_entry_per_channel(self) :
		await self.audit(Action.kick, reason="spam")
		text, = await self.leave()
		self.assertEqual(text.count("**was kicked**"), 1)
		self.set(ConfigMapping.AUTOMOD_LOG, base.OWN)
		await self.audit(Action.kick, reason="spam")
		text, = await self.leave()
		self.assertEqual((text.count("**was kicked**"), "".join(self.sent(base.OWN)).count("**was kicked**")), (1, 1))

	async def test_a_case_is_the_only_entry(self) :
		facts = {"number" : 1, "member_id" : 7101, "moderator_id" : MOD, "source" : CaseSource.STAFF, "reason" : "x",
		         "duration" : None, "evidence" : None}
		case = SimpleNamespace(type=CaseType.KICK, **facts)
		LogRouter.post(self.server, LogCategory.MODERATION, entries.case_opened(case))
		await self.audit(Action.kick, by=BOT)
		text, = await self.leave()
		self.assertNotIn("**was kicked**", text)
		self.assertEqual(text.count("case #1"), 1)
		key = "communication_disabled_until"
		args = self.member(), self.member(timeout=LATER), Action.member_update, change(key, new=LATER)
		self.assertEqual(await self.update(*args, by=BOT), [])
		self.assertEqual(len(await self.update(*args)), 1, "a timeout by hand has no case")

	async def test_the_name_of_someone_who_is_gone_already(self) :
		self.set(ConfigMapping.AUTOMOD_LOG, base.OWN)
		await self.leave()
		text, *_ = await self.log(Action.ban, target=7101, channel=base.OWN)
		self.assertIn("<@7101> (sam\\_ple) **was banned**", text)


class TestPrivacy(AuditLogCase) :

	async def test_a_channel_not_everyone_can_see(self) :
		for action, changes in ((Action.channel_create, [change("name", new="secret-plans")]),
		                        (Action.channel_update, [change("topic", "secret a", "secret b")]),
		                        (Action.channel_delete, [change("name", old="secret-plans")]),
		                        (Action.webhook_create, [change("name", new="secret"), change("channel_id", new=str(HIDDEN))])) :
			with self.subTest(action.name) :
				text = "\n".join(await self.log(action, *changes, target=HIDDEN, reason="secret reason"))
				self.assertIn(str(HIDDEN), text)
				self.assertNotIn("secret", text)
				self.assertIn(f"by <@{MOD}>", text)

	async def test_a_closed_log_shows_it(self) :
		self.place(base.DEFAULT, "log", CLOSED)
		text = "\n".join(await self.log(Action.channel_delete, change("name", old="secret-plans"), target=HIDDEN))
		self.assertIn("**secret-plans**", text)

	async def test_threads_in_a_hidden_channel_and_private_ones(self) :
		for parent, private in ((HIDDEN, False), (PLACE, True)) :
			self.thread(parent, "secret thread", private)
			text = "\n".join(await self.log(Action.thread_create, change("name", new="secret thread"), target=THREAD))
			self.assertIn(f"<#{THREAD}>", text)
			self.assertNotIn("secret", text)

	async def test_a_webhook_in_an_unknown_channel(self) :
		text = "\n".join(await self.log(Action.webhook_update, change("name", "secret a", "secret b"), target=5))
		self.assertIn("**Webhook changed**: `5`", text)
		self.assertNotIn("secret", text)

	def test_who_can_read(self) :
		role, vip = Target(ROLE, HELPER), Target(ROLE, VIP)
		staff = CLOSED | {role : Override(allow=VIEW)}
		someone = CLOSED | {Target(MEMBER, MOD) : Override(allow=VIEW)}
		for log, channel, expected in (
			({}, {}, True), ({}, CLOSED, False), (CLOSED, {}, True), (staff, staff, True), (CLOSED, staff, True),
			(staff, CLOSED, False), (staff, CLOSED | {vip : Override(allow=VIEW)}, False), (someone, staff, False),
			(someone, someone, True), (staff, {vip : Override(deny=VIEW)}, False), ({}, {vip : Override(deny=VIEW)}, False),
		) :
			with self.subTest(log=log, channel=channel) :
				self.assertEqual(everyone_sees(self.server, log, channel), expected)


class TestGone(AuditLogCase) :

	async def test_a_channel_that_was_deleted_before_its_entry(self) :
		from listeners.AuditLogListener import AuditLogListener
		listener = AuditLogListener(SimpleNamespace(get_guild=lambda i : self.server))
		for ignored, channel_id, count in ((None, 7401, 1), (7499, 7402, 0)) :
			if ignored :
				self.set(ConfigMapping.LOG_IGNORED_CHANNELS, ignored)
			channel = self.place(channel_id, "old", category_id=7499)
			channel.guild = self.server
			del self.channels[channel_id]
			for first in ("event", "entry") :
				with self.subTest(first=first, ignored=ignored) :
					AuditLogs.reset()
					if first == "event" :
						await listener.on_guild_channel_delete(channel)
						lines = await self.log(Action.channel_delete, change("name", old="old"), target=channel_id)
					else :
						asyncio.get_running_loop().call_later(0.005, lambda : AuditLogs.gone(self.server, Place.of(channel)))
						lines = await self.log(Action.channel_delete, change("name", old="old"), target=channel_id, wait=0.05)
					self.assertEqual(len(lines), count)
					self.assertTrue(all("**old**" in line for line in lines))

	async def test_a_thread_that_was_closed_or_deleted(self) :
		from listeners.AuditLogListener import AuditLogListener
		listener = AuditLogListener(SimpleNamespace(get_guild=lambda i : self.server))
		public = discord.ChannelType.public_thread
		await listener.on_raw_thread_update(SimpleNamespace(guild_id=base.GUILD, thread_id=THREAD, parent_id=PLACE,
		                                                    thread_type=public, data={"name" : "my question"}))
		first, line = await self.log(Action.thread_update, change("archived", False, True), target=THREAD)
		self.assertIn(f"(**my question**) in <#{PLACE}>", first)
		await listener.on_raw_thread_delete(SimpleNamespace(guild_id=base.GUILD, thread_id=THREAD, parent_id=PLACE,
		                                                    thread_type=public, thread=None))
		first, = await self.log(Action.thread_delete, change("name", old="my question"), target=THREAD)
		self.assertIn("**my question**", first)

	async def test_one_nobody_knows_is_logged_without_its_name(self) :
		text = "\n".join(await self.log(Action.thread_delete, change("name", old="secret"), target=THREAD, wait=0.05))
		self.assertIn(f"**Thread deleted**: `{THREAD}`", text)
		self.assertNotIn("secret", text)

	def test_memory_is_short(self) :
		with patch.object(AuditLogs.time, "monotonic", return_value=100.0) :
			AuditLogs.logged_already(self.server, 1)
		with patch.object(AuditLogs.time, "monotonic", return_value=100.0 + AuditLogs.KEEP) :
			self.assertIsNone(AuditLogs._recall("logged", base.GUILD, 1))
			AuditLogs.logged_already(self.server, 2)
		self.assertEqual(len(AuditLogs._remembered), 1)


if __name__ == "__main__" :
	unittest.main()
