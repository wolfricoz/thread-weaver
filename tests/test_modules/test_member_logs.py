"""Tests for the member log (listeners/MemberLogs.py, MemberJoins.py, classes/logging/AuditTrail.py, overhaul item 04-3).

Every change is logged once, with who did it when Discord's audit log says so, whichever of the two events comes
first. Members and audit log entries are discord.py's own, built from the data Discord sends.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import AuditLogAction

from classes.logging import AuditTrail
from classes.logging.AuditTrail import Change
from classes.logging.LogRouter import LogCategory
from listeners import MemberJoins as joins
from listeners.AuditLogListener import AuditLogListener
from listeners.MemberLogs import MemberLogs
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_log_router as base

MEMBER, MOD, HELPER, VIP = 7101, 7102, 7201, 7202
NOW = datetime.now(timezone.utc)
LATER = (NOW + timedelta(hours=1)).isoformat()


class MemberLogCase(base.LogTestCase) :

	def setUp(self) :
		super().setUp()
		AuditTrail.reset()
		for name, value in (("WAIT", 0.05), ("STEP", 0.005)) :
			patcher = patch.object(AuditTrail, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.state = MagicMock()
		self.state.store_user = lambda data, **_ : discord.User(state=self.state, data=data)
		self.server = MagicMock(spec=discord.Guild, id=base.GUILD, _state=self.state)
		self.server.get_channel_or_thread.side_effect = lambda i : self.channels.get(i)
		self.server.me = SimpleNamespace(id=1, guild_permissions=discord.Permissions(view_audit_log=True))
		roles = {i : discord.Role(guild=self.server, state=self.state, data={"id" : str(i), "name" : "r", "position" : 1})
		         for i in (HELPER, VIP)}
		self.server.get_role.side_effect = roles.get
		self.server.default_role = None
		members = {MOD : self.member(MOD, "mod")}
		self.server.get_member.side_effect = members.get
		self.listener = MemberLogs(SimpleNamespace(get_guild=lambda i : self.server if i == base.GUILD else None))
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, base.DEFAULT)

	def tearDown(self) :
		AuditTrail.reset()
		super().tearDown()

	def member(self, user_id=MEMBER, name="sam_ple", nick=None, roles=(), timeout=None) -> discord.Member :
		user = {"id" : str(user_id), "username" : name, "discriminator" : "0", "global_name" : None, "avatar" : None}
		return discord.Member(state=self.state, guild=self.server, data={
			"user" : user, "nick" : nick, "roles" : [str(role) for role in roles], "flags" : 0,
			"joined_at" : NOW.isoformat(), "communication_disabled_until" : timeout})

	def entry(self, action: AuditLogAction, *changes, target=MEMBER, by=MOD, reason=None) -> discord.AuditLogEntry :
		return discord.AuditLogEntry(
			users={}, integrations={}, app_commands={}, automod_rules={}, webhooks={}, guild=self.server,
			data={"id" : "1", "action_type" : action.value, "target_id" : str(target), "user_id" : str(by),
			      "reason" : reason, "changes" : list(changes)})

	async def audit(self, *args, **kwargs) :
		await AuditLogListener(None).on_audit_log_entry_create(self.entry(*args, **kwargs))

	async def update(self, before, after, *entry, late=False, **kwargs) -> list[str] :
		"""The change and its audit log entry, in either order. Returns what was logged."""
		already = len(self.sent(base.DEFAULT))
		if entry and not late :
			await self.audit(*entry, **kwargs)
		change = asyncio.create_task(self.listener.on_member_update(before, after))
		if entry and late :
			await asyncio.sleep(0.01)
			await self.audit(*entry, **kwargs)
		await change
		await self.drain()
		return self.sent(base.DEFAULT)[already :]

	async def leave(self, user=None) -> list[str] :
		already = len(self.sent(base.DEFAULT))
		await self.listener.on_raw_member_remove(SimpleNamespace(guild_id=base.GUILD, user=user or self.member()))
		await self.drain()
		return self.sent(base.DEFAULT)[already :]


class TestChanges(MemberLogCase) :

	async def test_roles_with_who_gave_them(self) :
		for late in (False, True) :
			with self.subTest(late=late) :
				text, = await self.update(
					self.member(roles=[VIP]), self.member(roles=[HELPER]), AuditLogAction.member_role_update,
					{"key" : "$add", "new_value" : [{"id" : str(HELPER), "name" : "r"}]},
					{"key" : "$remove", "new_value" : [{"id" : str(VIP), "name" : "r"}]}, reason="pro*moted*", late=late)
				self.assertIn(f"<@{MEMBER}> (sam\\_ple)", text)
				self.assertIn(f"got <@&{HELPER}> and lost <@&{VIP}> by <@{MOD}>", text)
				self.assertIn("Reason: pro\\*moted\\*", text)

	async def test_another_role_change_is_not_mistaken_for_this_one(self) :
		text, = await self.update(self.member(), self.member(roles=[HELPER]), AuditLogAction.member_role_update,
		                          {"key" : "$add", "new_value" : [{"id" : str(VIP), "name" : "r"}]})
		self.assertIn(f"got <@&{HELPER}>", text)
		self.assertNotIn(f"<@{MOD}>", text)

	async def test_an_entry_answers_once(self) :
		change = {"key" : "$add", "new_value" : [{"id" : str(HELPER), "name" : "r"}]}
		first, = await self.update(self.member(), self.member(roles=[HELPER]), AuditLogAction.member_role_update, change)
		second, = await self.update(self.member(), self.member(roles=[HELPER]))
		self.assertIn(f"by <@{MOD}>", first)
		self.assertNotIn(f"<@{MOD}>", second)

	async def test_nickname(self) :
		text, = await self.update(self.member(nick="old"), self.member(nick="**new**"), AuditLogAction.member_update,
		                          {"key" : "nick", "old_value" : "old", "new_value" : "**new**"})
		self.assertIn(f"from “old” to “\\*\\*new\\*\\*” by <@{MOD}>", text)
		text, = await self.update(self.member(nick="old"), self.member(), AuditLogAction.member_update,
		                          {"key" : "nick", "old_value" : "old"})
		self.assertIn(f"from “old” to none by <@{MOD}>", text)

	async def test_timeout_given_and_removed(self) :
		key = "communication_disabled_until"
		text, = await self.update(self.member(), self.member(timeout=LATER), AuditLogAction.member_update,
		                          {"key" : key, "new_value" : LATER}, reason="spam")
		self.assertIn("**was timed out** until <t:", text)
		self.assertIn(f"by <@{MOD}> (mod). Reason: spam", text)
		text, = await self.update(self.member(timeout=LATER), self.member(), AuditLogAction.member_update,
		                          {"key" : key, "old_value" : LATER})
		self.assertIn(f"**timeout** removed by <@{MOD}>", text)

	async def test_two_changes_at_once_are_two_entries(self) :
		await self.update(self.member(), self.member(nick="x", roles=[HELPER]))
		lines = "\n".join(self.sent(base.DEFAULT)).split("\n")
		self.assertEqual(len(lines), 2)
		self.assertIn("**nickname**", lines[0])
		self.assertIn("**roles**", lines[1])

	async def test_other_updates_and_an_old_timeout_are_not_logged(self) :
		old = (NOW - timedelta(days=1)).isoformat()
		self.assertEqual(await self.update(self.member(), self.member()), [])
		self.assertEqual(await self.update(self.member(timeout=old), self.member()), [])

	async def test_without_view_audit_log_there_is_no_wait(self) :
		self.server.me.guild_permissions = discord.Permissions.none()
		with patch.object(AuditTrail, "WAIT", 60) :
			text, = await asyncio.wait_for(self.update(self.member(), self.member(nick="x")), 5)
		self.assertIn("**nickname**", text)

	async def test_the_ignore_lists_count_for_both(self) :
		self.set(ConfigMapping.LOG_IGNORED_BOTS, MOD)  # say, a bot that hands out roles all day
		change = {"key" : "$add", "new_value" : [{"id" : str(HELPER), "name" : "r"}]}
		args = self.member(), self.member(roles=[HELPER]), AuditLogAction.member_role_update, change
		self.assertEqual(await self.update(*args), [])
		self.assertEqual(len(await self.update(*args, by=7999)), 1)
		self.set(ConfigMapping.LOG_IGNORED_USERS, MEMBER)
		self.assertEqual(await self.update(*args, by=7999), [])
		self.assertEqual(await self.leave(), [])

	async def test_nothing_is_done_while_the_module_is_off(self) :
		self.switch(False)
		with patch.object(AuditTrail, "note") as note, patch.object(AuditTrail, "find") as find, \
				patch("listeners.MemberLogs.LogRouter") as router :
			await self.audit(AuditLogAction.kick)
			await self.update(self.member(), self.member(nick="x"))
			await self.leave()
		for untouched in (note, find, router.wants, router.post) :
			untouched.assert_not_called()


class TestLeaving(MemberLogCase) :

	async def test_left_kicked_or_banned(self) :
		self.assertIn("**left**", (await self.leave())[0])
		await self.audit(AuditLogAction.kick, reason="spam")
		text, = await self.leave()
		self.assertIn(f"**was kicked** by <@{MOD}> (mod). Reason: spam", text)
		await self.audit(AuditLogAction.ban)
		self.assertIn(f"**was banned** by <@{MOD}>", (await self.leave())[0])
		await self.audit(AuditLogAction.kick, target=7999)
		self.assertIn("**left**", (await self.leave())[0], "someone else was kicked")

	async def test_a_member_the_bot_did_not_know(self) :
		user = discord.User(state=self.state, data={"id" : "7300", "username" : "x", "discriminator" : "0", "avatar" : None})
		text, = await self.leave(user)
		self.assertIn("<@7300>", text)


class TestTrail(MemberLogCase) :

	def test_entries_are_forgotten(self) :
		for _ in range(3) :
			AuditTrail.note(self.entry(AuditLogAction.kick))
		AuditTrail.note(self.entry(AuditLogAction.channel_create))
		self.assertEqual(len(AuditTrail._expiry), 3)
		with patch.object(AuditTrail.time, "monotonic", return_value=AuditTrail.time.monotonic() + AuditTrail.KEEP + 1) :
			self.assertIsNone(AuditTrail.take(base.GUILD, MEMBER, (Change.KICK,)))
		self.assertEqual((dict(AuditTrail._entries), len(AuditTrail._expiry)), ({}, 0))


class TestJoins(MemberLogCase) :

	async def test_a_join_is_logged(self) :
		cog = joins.MemberJoins(bot=None)
		await cog.on_member_join(self.member())
		await self.drain()
		text, = self.sent(base.DEFAULT)
		self.assertIn(f"<@{MEMBER}> (sam\\_ple) **joined**. Account made <t:", text)
		self.switch(False)
		with patch.object(joins, "LogRouter") as router :
			await cog.on_member_join(self.member())
		router.post.assert_not_called()

	async def test_members_have_their_own_channel(self) :
		self.set(ConfigMapping.LOG_MEMBERS_CHANNEL, base.OWN)
		await joins.MemberJoins(bot=None).on_member_join(self.member())
		await self.drain()
		self.assertEqual((len(self.sent(base.OWN)), self.sent(base.DEFAULT)), (1, []))
		self.assertEqual(LogCategory.MEMBERS, "members")

	async def test_one_that_fails_does_not_stop_the_next(self) :
		calls = []

		def broken(member) :
			raise RuntimeError("boom")

		later = AsyncMock()
		with patch.object(joins, "ON_JOIN", [calls.append, broken, later]), self.assertLogs(level="ERROR") as logs :
			await joins.MemberJoins(bot=None).on_member_join(self.member())
		self.assertEqual(len(calls), 1)
		later.assert_awaited_once()
		self.assertIn("broken failed", logs.output[0])


if __name__ == "__main__" :
	unittest.main()
