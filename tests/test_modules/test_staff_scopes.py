"""Tests for staff scopes (classes/kernel/StaffScopes.py, /staff group, overhaul item 03-1).

Each group can use exactly its scopes, in its channels; without groups Discord permissions decide as before; only the
server owner can change groups, and every change is logged. Runs against the test database; Discord is stubbed.
"""
import asyncio
import inspect
import itertools
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands
from sqlalchemy.exc import OperationalError

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import PostControls, Solved  # noqa: E402
from classes.discordcontrollers.forum.AutoMod import AutoMod, AutoModActions  # noqa: E402
from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.kernel.StaffScopes import (ADMIN, ADMINS, FORUM_STAFF, MODERATOR, MODERATORS_UP, NOBODY, SCOPES, SENIOR,  # noqa: E402
                                        SENIORS_UP, Scope, StaffGroupError, has_scope, require_scope)
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.StaffScopeTransactions import StaffScopeTransactions  # noqa: E402
from modules import Staff  # noqa: E402
from modules.Staff import StaffCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402

GUILD, OTHER_GUILD, OWNER, MEMBER = 1301, 1302, 1, 2
MOD_ROLE, SENIOR_ROLE, ADMIN_ROLE, EXTRA_ROLE = 11, 12, 13, 14
CATEGORY, CHANNEL, FORUM, POST, ELSEWHERE = 100, 101, 102, 103, 104
LOG = 900
TEST_SCOPES = {scope.name : scope for scope in (
	Scope("test.warn", "warn members", MODERATORS_UP, ("manage_messages",)),
	Scope("test.delete", "delete cases", SENIORS_UP, ("manage_guild",)),
	Scope("test.panic", "start panic mode", ADMINS, ()),
	Scope("test.writer", "change permissions", NOBODY, ("administrator",)),
)}
ALL = {FORUM_STAFF, *TEST_SCOPES}


def run(coro) :
	return asyncio.run(coro)


class ScopeTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		StaffScopes.clear_cache()
		Queue().clear()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		config = {Modules.get(Modules.MODERATION).key : "ENABLED", ConfigMapping.AUTOMOD_LOG.value : str(LOG)}
		self.config = config
		self.patches = [patch.dict(SCOPES, {FORUM_STAFF : SCOPES[FORUM_STAFF], **TEST_SCOPES}, clear=True),
		                patch.dict(ConfigData().data, {str(GUILD) : config, str(OTHER_GUILD) : {}})]
		for p in self.patches :
			p.start()
		self.log = SimpleNamespace(id=LOG, send=AsyncMock())
		self.guild = SimpleNamespace(id=GUILD, owner_id=OWNER, owner=None, me=None, text_channels=[],
		                             get_channel=lambda i : self.log if i == LOG else None)
		self.owner = self.member(user_id=OWNER, administrator=True)

	def tearDown(self) :
		for p in reversed(self.patches) :
			p.stop()
		for task in Queue().low_priority_queue :
			task.close()
		Queue().clear()
		StaffScopes.clear_cache()
		drop_bot_database()

	def member(self, *roles, user_id=MEMBER, guild=None, **permissions) :
		guild = guild or self.guild
		return SimpleNamespace(id=user_id, guild=guild, mention=f"<@{user_id}>",
		                       roles=[SimpleNamespace(id=i) for i in (guild.id, *roles)],
		                       guild_permissions=discord.Permissions(**permissions))

	def role(self, role_id=MOD_ROLE, default=False, managed=False) :
		return SimpleNamespace(id=role_id, mention=f"<@&{role_id}>", is_default=lambda : default, managed=managed)

	def channel(self, channel_id=CHANNEL, category_id=None, **here) :
		return SimpleNamespace(id=channel_id, category_id=category_id, mention=f"<#{channel_id}>",
		                       permissions_for=lambda member : discord.Permissions(**here))

	def post(self, forum) :
		thread = MagicMock(spec=discord.Thread, id=POST, parent_id=FORUM)
		thread.parent = forum
		return thread

	def scopes(self, member, channel=None) :
		return {scope for scope in SCOPES if has_scope(member, scope, channel)}

	def add(self, group=MODERATOR, role_id=MOD_ROLE) :
		return StaffScopes.set_role(self.owner, group, self.role(role_id))

	def logged(self) :
		async def drain() :
			while not Queue().empty() :
				await Queue().start()

		run(drain())
		return [call.args[0] for call in self.log.send.await_args_list]


class TestWithoutGroups(ScopeTestCase) :

	def test_forum_staff_is_exactly_the_old_rule(self) :
		names = ("administrator", "manage_messages", "manage_guild", "manage_channels", "manage_threads", "kick_members")
		for count in range(len(names) + 1) :
			for held in itertools.combinations(names, count) :
				member = self.member(MOD_ROLE, **dict.fromkeys(held, True))
				old = bool(set(held) & {"administrator", "manage_messages", "manage_guild", "manage_channels"})
				for channel in (None, self.channel()) :  # channel overrides never mattered
					self.assertEqual(AutoMod().is_staff(member, channel), AutoModActions.ALLOW if old else None, held)
					self.assertEqual(Solved.is_staff(member, channel), old, held)

	def test_the_scopes_discord_permission(self) :
		self.assertEqual(self.scopes(self.member()), set())
		self.assertEqual(self.scopes(self.member(manage_messages=True)), {FORUM_STAFF, "test.warn"})
		self.assertEqual(self.scopes(self.member(manage_guild=True)), {FORUM_STAFF, "test.delete"})
		self.assertEqual(self.scopes(self.member(administrator=True)), ALL)

	def test_a_channel_that_takes_the_permission_away(self) :
		member = self.member(manage_messages=True)
		self.assertTrue(has_scope(member, "test.warn", self.channel(manage_messages=True)))
		self.assertFalse(has_scope(member, "test.warn", self.channel(send_messages=True)))
		self.assertFalse(has_scope(self.member(), "test.warn", self.channel(manage_messages=True)),
		                 "a permission in one channel isn't the server's permission")
		hidden = self.post(None)
		hidden.permissions_for.side_effect = discord.ClientException("Parent channel not found")
		self.assertFalse(has_scope(member, "test.warn", hidden))

	def test_another_servers_groups_dont_matter(self) :
		StaffScopeTransactions().set_role(OTHER_GUILD, MOD_ROLE, MODERATOR, "test.warn", None)
		self.assertEqual(self.scopes(self.member(MOD_ROLE)), set())
		self.assertEqual(self.scopes(self.member(manage_messages=True)), {FORUM_STAFF, "test.warn"})


class TestGroups(ScopeTestCase) :

	def test_each_group_has_exactly_its_preset(self) :
		self.add(MODERATOR, MOD_ROLE)
		self.add(SENIOR, SENIOR_ROLE)
		self.add(ADMIN, ADMIN_ROLE)
		self.assertEqual(self.scopes(self.member(MOD_ROLE)), {FORUM_STAFF, "test.warn"})
		self.assertEqual(self.scopes(self.member(SENIOR_ROLE)), {FORUM_STAFF, "test.warn", "test.delete"})
		self.assertEqual(self.scopes(self.member(ADMIN_ROLE)), ALL - {"test.writer"})
		self.assertEqual(self.scopes(self.member()), set())
		self.assertEqual(self.scopes(self.owner), ALL)

	def test_discord_permissions_no_longer_count(self) :
		self.add()
		self.assertEqual(self.scopes(self.member(administrator=True, manage_guild=True, manage_messages=True)), set())
		self.assertEqual(self.scopes(self.member(MOD_ROLE, administrator=True)), {FORUM_STAFF, "test.warn"})

	def test_switching_the_module_off_doesnt_lift_the_limits(self) :
		self.add()
		self.config[Modules.get(Modules.MODERATION).key] = "DISABLED"
		self.assertEqual(self.scopes(self.member(manage_guild=True)), set())

	def test_allow_deny_and_reset(self) :
		self.add()
		self.add(MODERATOR, EXTRA_ROLE)
		self.add(SENIOR, SENIOR_ROLE)
		StaffScopes.allow(self.owner, MODERATOR, "test.writer")
		StaffScopes.deny(self.owner, MODERATOR, "test.warn")
		for role in (MOD_ROLE, EXTRA_ROLE) :
			self.assertEqual(self.scopes(self.member(role)), {FORUM_STAFF, "test.writer"})
		self.assertEqual(self.scopes(self.member(SENIOR_ROLE)), {FORUM_STAFF, "test.warn", "test.delete"})
		self.add(MODERATOR, ADMIN_ROLE)
		self.assertEqual(self.scopes(self.member(ADMIN_ROLE)), {FORUM_STAFF, "test.writer"}, "same as the group")
		StaffScopes.reset(self.owner, MODERATOR)
		self.assertEqual(self.scopes(self.member(MOD_ROLE)), {FORUM_STAFF, "test.warn"})

	def test_a_group_denied_everything_still_counts_as_a_group(self) :
		self.add()
		StaffScopes.deny(self.owner, MODERATOR, FORUM_STAFF)
		StaffScopes.deny(self.owner, MODERATOR, "test.warn")
		self.assertEqual(self.scopes(self.member(MOD_ROLE, administrator=True)), set())

	def test_only_in_its_channels(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel())
		member = self.member(MOD_ROLE)
		self.assertTrue(has_scope(member, "test.warn", self.channel()))
		self.assertFalse(has_scope(member, "test.warn", self.channel(ELSEWHERE)))
		self.assertFalse(has_scope(member, "test.warn"), "without a channel it can't be checked")
		self.assertFalse(has_scope(member, "test.warn", SimpleNamespace(id=5)))
		self.assertTrue(has_scope(self.owner, "test.warn", self.channel(ELSEWHERE)))
		StaffScopes.limit(self.owner, MODERATOR, self.channel(FORUM))
		self.assertTrue(has_scope(member, "test.warn", self.post(self.channel(FORUM))), "a forum's posts")
		self.assertTrue(has_scope(member, "test.warn", self.channel()), "still there")

	def test_a_category_covers_its_channels_and_their_threads(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel(CATEGORY))
		member = self.member(MOD_ROLE)
		self.assertTrue(has_scope(member, "test.warn", self.channel(CHANNEL, CATEGORY)))
		self.assertTrue(has_scope(member, "test.warn", self.post(self.channel(FORUM, CATEGORY))))
		self.assertFalse(has_scope(member, "test.warn", self.channel(CHANNEL, CATEGORY + 50)))
		self.assertFalse(has_scope(member, "test.warn", self.post(None)))

	def test_two_groups_dont_mix(self) :
		self.add(MODERATOR, MOD_ROLE)
		self.add(ADMIN, ADMIN_ROLE)
		StaffScopes.limit(self.owner, ADMIN, self.channel())
		member = self.member(MOD_ROLE, ADMIN_ROLE)
		self.assertTrue(has_scope(member, "test.panic", self.channel()))
		self.assertFalse(has_scope(member, "test.panic", self.channel(ELSEWHERE)))
		self.assertTrue(has_scope(member, "test.warn", self.channel(ELSEWHERE)))

	def test_a_new_scope_isnt_given_to_existing_groups(self) :
		self.add()
		SCOPES["test.new"] = Scope("test.new", "do something new", MODERATORS_UP, ("manage_messages",))
		StaffScopes.clear_cache()
		self.assertFalse(has_scope(self.member(MOD_ROLE), "test.new"))
		StaffScopes.reset(self.owner, MODERATOR)
		self.assertTrue(has_scope(self.member(MOD_ROLE), "test.new"))

	def test_saved_across_a_restart(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel())
		StaffScopes.clear_cache()
		self.assertTrue(has_scope(self.member(MOD_ROLE), "test.warn", self.channel()))
		self.assertFalse(has_scope(self.member(MOD_ROLE), "test.warn", self.channel(ELSEWHERE)))


class TestInDoubt(ScopeTestCase) :

	def test_an_unknown_scope(self) :
		with self.assertRaises(KeyError) :
			has_scope(self.owner, "test.wrn")
		with self.assertRaises(KeyError) :
			require_scope("test.wrn")

	def test_a_broken_scope_fails_at_import(self) :
		for name, presets, permissions in (("warn", (), ()), ("a.b,c.d", (), ()), ("a.b", ("mods",), ()),
		                                   ("a.b", (), ("manage_mesages",))) :
			with self.assertRaises(ValueError) :
				Scope(name, "x", presets, permissions)

	def test_the_database_fails(self) :
		with patch.object(StaffScopeTransactions, "for_server", side_effect=OperationalError("x", {}, Exception())) :
			self.assertFalse(has_scope(self.member(administrator=True), "test.warn"))
		self.assertTrue(has_scope(self.member(administrator=True), "test.warn"), "the failure isn't remembered")

	def test_stored_rows_that_make_no_sense(self) :
		StaffScopeTransactions().set_role(GUILD, MOD_ROLE, MODERATOR, "", "")
		StaffScopeTransactions().set_role(GUILD, SENIOR_ROLE, SENIOR, "test.warn,gone.scope", "x,,")
		for role in (MOD_ROLE, SENIOR_ROLE) :
			self.assertEqual(self.scopes(self.member(role, administrator=True), self.channel()), set())

	def test_a_failed_change_isnt_reported_as_done(self) :
		self.add()
		self.logged()
		with patch("sqlalchemy.orm.Session.commit", side_effect=OperationalError("x", {}, Exception())), \
				self.assertRaises(OperationalError) :
			StaffScopes.remove_role(self.owner, MOD_ROLE)
		self.assertEqual(len(self.logged()), 1, "only the add")
		self.assertTrue(has_scope(self.member(MOD_ROLE), "test.warn"))


class TestRequireScope(ScopeTestCase) :

	def allowed(self, member, channel, guild=...) :
		@app_commands.command(name="warn", description="x")
		@require_scope("test.warn")
		async def warn(interaction: discord.Interaction) :
			pass

		interaction = SimpleNamespace(user=member, channel=channel, guild=self.guild if guild is ... else guild)
		return run(warn._check_can_run(interaction))

	def test_the_channel_the_command_is_used_in(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel())
		self.assertTrue(self.allowed(self.member(MOD_ROLE), self.channel()))
		self.assertFalse(self.allowed(self.member(MOD_ROLE), self.channel(ELSEWHERE)))
		self.assertFalse(self.allowed(self.member(MOD_ROLE), None))
		self.assertFalse(self.allowed(self.member(administrator=True), self.channel()))

	def test_outside_a_server(self) :
		self.assertFalse(self.allowed(SimpleNamespace(id=OWNER), self.channel(), guild=None))


class TestChanging(ScopeTestCase) :

	def changes(self, by) :
		return (lambda : StaffScopes.set_role(by, ADMIN, self.role()), lambda : StaffScopes.remove_role(by, MOD_ROLE),
		        lambda : StaffScopes.allow(by, MODERATOR, "test.panic"), lambda : StaffScopes.deny(by, MODERATOR, "test.warn"),
		        lambda : StaffScopes.reset(by, MODERATOR), lambda : StaffScopes.limit(by, MODERATOR, self.channel()),
		        lambda : StaffScopes.unlimit(by, MODERATOR))

	def test_only_the_owner(self) :
		self.add()
		for scope in SCOPES :
			if scope not in ("test.warn", FORUM_STAFF) :
				StaffScopes.allow(self.owner, MODERATOR, scope)
		before = StaffScopes.groups(GUILD)
		self.logged()
		self.log.send.reset_mock()
		members = (self.member(MOD_ROLE, administrator=True), self.member(manage_guild=True), self.member())
		for by in members :
			for change in self.changes(by) :
				with self.assertRaisesRegex(StaffGroupError, "Only the server owner") :
					change()
		StaffScopes.clear_cache()
		self.assertEqual(StaffScopes.groups(GUILD), before)
		self.assertEqual(self.logged(), [])

	def test_no_scope_covers_the_groups_themselves(self) :
		for p in self.patches :
			p.stop()
		try :
			self.assertFalse([name for name in SCOPES if name.startswith("staff.")])
		finally :
			for p in self.patches :
				p.start()

	def test_every_change_is_logged_without_pinging(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel())
		StaffScopes.limit(self.owner, MODERATOR, self.channel(FORUM))
		StaffScopes.unlimit(self.owner, MODERATOR, self.channel(FORUM))
		StaffScopes.unlimit(self.owner, MODERATOR)
		StaffScopes.allow(self.owner, MODERATOR, "test.panic")
		StaffScopes.deny(self.owner, MODERATOR, "test.panic")
		StaffScopes.reset(self.owner, MODERATOR)
		StaffScopes.remove_role(self.owner, MOD_ROLE)
		logged = self.logged()
		self.assertEqual(len(logged), 9)
		self.assertTrue(all(text.startswith("🛡️ <@1> ") for text in logged))
		self.assertIn("start panic mode (`test.panic`)", logged[5])
		mentions = self.log.send.await_args.kwargs["allowed_mentions"]
		self.assertEqual((mentions.everyone, mentions.users, mentions.roles), (False, False, False))

	def test_log_channels(self) :
		del self.config[ConfigMapping.AUTOMOD_LOG.value]
		self.assertIn("isn't logged", self.add())
		self.assertEqual(self.logged(), [])
		self.config[ConfigMapping.CHANGE_LOG_CHANNEL.value] = str(LOG)
		self.assertNotIn("isn't logged", self.add(SENIOR, SENIOR_ROLE))
		self.assertEqual(len(self.logged()), 1)

	def test_cant_post_in_the_log(self) :
		self.log.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
		with patch.object(StaffScopes.PermissionNotice, "notify", new=AsyncMock()) as notify :
			self.add()
			self.logged()
		notify.assert_awaited_once()

	def test_a_role_has_one_group(self) :
		self.add(ADMIN, MOD_ROLE)
		self.add(MODERATOR, MOD_ROLE)
		self.assertEqual(self.scopes(self.member(MOD_ROLE)), {FORUM_STAFF, "test.warn"})
		with self.assertRaisesRegex(StaffGroupError, "already has") :
			self.add(MODERATOR, MOD_ROLE)

	def test_roles_that_arent_handed_out_by_hand(self) :
		for role in (self.role(GUILD, default=True), self.role(managed=True)) :
			with self.assertRaises(StaffGroupError) :
				StaffScopes.set_role(self.owner, MODERATOR, role)
		self.assertEqual(StaffScopes.groups(GUILD), ())

	def test_first_and_last_group_say_what_changes(self) :
		self.assertIn("first staff group", self.add())
		self.assertNotIn("first staff group", self.add(SENIOR, SENIOR_ROLE))
		self.assertNotIn("last staff group", StaffScopes.remove_role(self.owner, SENIOR_ROLE))
		self.assertIn("last staff group", StaffScopes.remove_role(self.owner, MOD_ROLE))
		self.assertTrue(has_scope(self.member(manage_messages=True), "test.warn"))

	def test_the_last_channel_doesnt_turn_into_everywhere(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel())
		with self.assertRaisesRegex(StaffGroupError, "only channel") :
			StaffScopes.unlimit(self.owner, MODERATOR, self.channel())
		self.assertFalse(has_scope(self.member(MOD_ROLE), "test.warn", self.channel(ELSEWHERE)))

	def test_refusals(self) :
		with self.assertRaisesRegex(StaffGroupError, "No role has") :
			StaffScopes.allow(self.owner, MODERATOR, "test.panic")
		self.add()
		for change in (lambda : StaffScopes.allow(self.owner, MODERATOR, "test.nope"),
		               lambda : StaffScopes.allow(self.owner, MODERATOR, "test.warn"),
		               lambda : StaffScopes.deny(self.owner, MODERATOR, "test.panic"),
		               lambda : StaffScopes.unlimit(self.owner, MODERATOR), lambda : StaffScopes.remove_role(self.owner, 5)) :
			with self.assertRaises(StaffGroupError) :
				change()


class TestForumFeatures(ScopeTestCase) :

	def test_forum_staff_follow_the_groups_and_their_channels(self) :
		self.add()
		StaffScopes.limit(self.owner, MODERATOR, self.channel(FORUM))
		here, elsewhere = self.post(self.channel(FORUM)), self.channel(ELSEWHERE)
		post = SimpleNamespace(owner_id=99)
		member, administrator = self.member(MOD_ROLE), self.member(administrator=True)
		self.assertEqual(AutoMod().is_staff(member, here), AutoModActions.ALLOW)
		self.assertIsNone(AutoMod().is_staff(member, elsewhere))
		self.assertIsNone(AutoMod().is_staff(administrator, here))
		self.assertTrue(PostControls.can_control(member, post, here))
		self.assertFalse(PostControls.can_control(administrator, post, here))
		self.assertTrue(Solved.can_reopen(member, post, here))
		self.assertFalse(Solved.can_reopen(member, post, elsewhere))


class TestCommands(ScopeTestCase) :

	def call(self, name, *args, by=None, **kwargs) :
		interaction = MagicMock(guild=self.guild, user=by or self.owner)
		interaction.response.send_message, interaction.followup.send = AsyncMock(), AsyncMock()
		run(getattr(StaffCommands, name).callback(StaffCommands(None), interaction, *args, **kwargs))
		calls = interaction.response.send_message.call_args_list + interaction.followup.send.call_args_list
		self.assertTrue(all(call.kwargs["ephemeral"] and len(call.args[0]) <= 2000 for call in calls))
		return "\n".join(call.args[0] for call in calls)

	def test_the_owner_sets_up_a_group(self) :
		moderator = app_commands.Choice(name="Moderator", value=MODERATOR)
		self.assertIn("no staff groups", self.call("list_groups"))
		self.assertIn("Done", self.call("add", moderator, self.role()))
		self.call("allow", moderator, "test.panic")
		self.call("deny", moderator, "test.warn")
		self.call("limit", moderator, self.channel())
		shown = self.call("list_groups")
		self.assertIn("Can: act as staff in forums, start panic mode", shown)
		self.assertIn("Can't: warn members", shown)
		self.assertIn(f"Where: <#{CHANNEL}>", shown)
		self.call("unlimit", moderator)
		self.call("reset", moderator)
		self.assertEqual(self.scopes(self.member(MOD_ROLE)), {FORUM_STAFF, "test.warn"})
		self.assertIn("no staff group", self.call("remove", role_id="nonsense"))
		self.assertIn("Done", self.call("remove", role_id=str(MOD_ROLE)))
		self.assertEqual(StaffScopes.groups(GUILD), ())

	def test_an_administrator_is_refused(self) :
		text = self.call("add", app_commands.Choice(name="Admin", value=ADMIN), self.role(),
		                 by=self.member(administrator=True))
		self.assertIn("Only the server owner", text)
		self.assertEqual(StaffScopes.groups(GUILD), ())

	def test_the_longest_list_fits(self) :
		for group in (MODERATOR, SENIOR, ADMIN) :
			for i in range(StaffScopes.MAX_ROLES) :
				StaffScopeTransactions().set_role(GUILD, 10 ** 18 + len(group) * 100 + i, group, "test.warn",
				                                  ",".join(str(10 ** 18 + n) for n in range(StaffScopes.MAX_CHANNELS)))
		self.assertEqual(self.call("list_groups").count("Where"), 3)

	def test_commands_belong_to_the_module(self) :
		cog = StaffCommands(None)
		self.config[Modules.get(Modules.MODERATION).key] = "DISABLED"
		interaction = SimpleNamespace(guild=self.guild, user=self.owner, permissions=discord.Permissions.all())
		commands = [c for c in cog.walk_app_commands() if isinstance(c, app_commands.Command)]
		self.assertEqual(len(commands), 8)
		for command in commands :
			with self.assertRaises(Modules.ModuleDisabled) :
				run(command._check_can_run(interaction))

	def test_autocomplete(self) :
		found = run(Staff._scopes(None, "PANIC"))
		self.assertEqual([choice.value for choice in found], ["test.panic"])
		self.assertTrue(inspect.iscoroutinefunction(Staff._scopes))


if __name__ == "__main__" :
	unittest.main()
