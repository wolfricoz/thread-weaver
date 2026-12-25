"""Tests for the permission check (/config permissioncheck, runbook items 11-2 and 14-6): the registry, what each module
says it needs, the report in Discord, the dashboard's answer, and that nobody learns about channels they can't see.

The server is real discord.py objects with a stand-in for Discord behind them, as in the permission writer's tests.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

import tests.test_modules.test_permission_access as base
from classes import configsetup
from classes.kernel import Modules, PermissionChecks
from classes.kernel.ConfigData import ConfigData
from classes.kernel.PermissionChecks import CHANNEL, ERROR, MISSING, NOT_SET, OK, ROLE, SERVER, Check, checks_for
from classes.logging.LogRouter import LogRouter
from classes.permissions.Dangerous import DANGEROUS_PERMISSIONS, describe_roles, powerful_roles
from classes.permissions import Overrides
from classes.permissions.Overrides import MEMBER, Override, Target, bits
from classes.utility import Sticky
from data.enums.AutoMod import Action
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from database.transactions.AutoresponderTransactions import AutoresponderTransactions
from database.transactions.CountingTransactions import CountingTransactions
from database.transactions.FeedTransactions import FeedTransactions
from database.transactions.ForumTransactions import ForumTransactions
from database.transactions.RolePanelTransactions import RolePanelTransactions
from database.transactions.TicketTransactions import TicketTransactions
from modules.Config import Config
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_permission_access import ADMIN, ADMINS, GENERAL, GUILD, MEMBERS, MOD, MOD_ROLE, OTHER, OWNER
from tests.test_modules.test_permission_writer import BOT, BOT_ROLE, FORUM, HIGH

ALL = discord.Permissions.all().value & ~bits("administrator")
STAFF_ROOM, GONE = 7001, 999
SEE = bits("view_channel")
HIDDEN = {Target(Overrides.ROLE, GUILD) : Override(deny=SEE), Target(Overrides.ROLE, MOD_ROLE) : Override(allow=SEE),
          Target(Overrides.ROLE, BOT_ROLE) : Override(allow=SEE)}


class CheckCase(base.CommandTestCase) :

	def setUp(self) :
		super().setUp()
		self.config.clear()
		self.use(ALL)
		LogRouter.reset()
		Sticky.reset()
		self.addCleanup(LogRouter.reset)
		self.addCleanup(Sticky.reset)
		self.cog = Config(SimpleNamespace())

	def use(self, bot_permissions) :
		super().use(bot_permissions)
		self.guild.owner_id = OWNER
		self.guild.unavailable = False
		self.server.add(discord.TextChannel, STAFF_ROOM, "staff-room", 0)
		self.server.set(STAFF_ROOM, HIDDEN)

	def on(self, *modules) :
		for name in modules :
			ConfigData().add_key(GUILD, Modules.get(name).key, "ENABLED", overwrite=True)

	def setting(self, key, value) :
		ConfigData().add_key(GUILD, key, value, overwrite=True)

	def take(self, channel_id, *permissions) :
		"""Denies the bot these permissions in a channel."""
		self.server.set(channel_id, {Target(MEMBER, BOT) : Override(deny=bits(*permissions))})

	def issues(self, *viewers) :
		"""{title: text} of every problem."""
		return {check.title : check.text for check in self.audit(*viewers).issues()}

	def audit(self, *viewers) :
		return configsetup.audit(self.guild, [self.member(viewer) for viewer in viewers or [OWNER]])


class TestRegistry(CheckCase) :

	def test_every_module_has_a_check(self) :
		self.assertEqual(set(Modules.REGISTRY), PermissionChecks.registered())

	def test_a_server_with_every_permission_and_nothing_on_is_fine(self) :
		self.assertEqual(self.issues(), {})

	def test_an_unknown_module_is_refused(self) :
		with self.assertRaises(KeyError) :
			checks_for("NOPE")

	def test_only_modules_that_are_on_are_checked(self) :
		asked = []
		registry = {Modules.FEEDS : [lambda guild : asked.append("feeds") or []],
		            Modules.ROLES : [lambda guild : asked.append("roles") or []]}
		with patch.object(PermissionChecks, "_registry", registry) :
			PermissionChecks.run(self.guild)
			self.assertEqual(asked, [])
			self.on(Modules.ROLES)
			PermissionChecks.run(self.guild)
		self.assertEqual(asked, ["roles"])

	def test_a_check_that_fails_does_not_stop_the_others(self) :
		def broken(guild) :
			yield Check(CHANNEL, "Before", ERROR, "half")
			raise RuntimeError("secret")

		registry = {"CORE" : [broken], Modules.FEEDS : [lambda guild : [Check(CHANNEL, "Feed")]]}
		self.on(Modules.FEEDS)
		with patch.object(PermissionChecks, "_registry", registry), self.assertLogs(level="ERROR") :
			found = PermissionChecks.run(self.guild)
		self.assertIn("Feed", [check.title for check in found])
		self.assertIn("Something went wrong", next(check for check in found if check.title == "Core").text)
		self.assertNotIn("secret", str([check.text for check in found]))

	def test_a_permission_two_modules_need_is_shown_once(self) :
		self.use(ALL & ~bits("manage_roles"))
		self.on(Modules.ROLES, Modules.SAFETY)
		found = self.audit()
		self.assertEqual([check.title for check in found.issues(SERVER)].count("Manage Roles"), 1)
		text = configsetup.embeds(found)[0].fields[0].value
		self.assertIn("❌ **Roles**", text)
		self.assertIn("❌ **Safety**", text)

	def test_needed_by_one_module_is_needed(self) :
		self.use(ALL & ~bits("moderate_members"))
		self.on(Modules.SAFETY)
		self.assertNotIn("Timeout Members", self.issues())  # raid detection is off
		self.on(Modules.MODERATION)
		self.assertIn("Timeout Members", self.issues())


class TestModules(CheckCase) :

	def test_core(self) :
		self.use(ALL & ~bits("manage_threads"))
		self.assertEqual(list(self.issues()), ["Manage Threads"])
		self.assertEqual({check.missing for check in self.audit().issues()}, {("manage_threads",)})

	def test_forums(self) :
		ForumTransactions().add(FORUM, GUILD, "help")
		self.on(Modules.FORUMS)
		self.assertEqual(self.issues(), {})
		self.take(FORUM, "manage_threads")
		self.assertEqual(self.issues(), {"Forum help" : f"<#{FORUM}> is missing: Manage Threads"})

	def test_an_ignored_forum_is_not_checked(self) :
		ForumTransactions().add(FORUM, GUILD, "help")
		self.on(Modules.FORUMS)
		self.take(FORUM, "manage_threads")
		self.setting(ConfigMapping.IGNORED_CHANNELS, str(FORUM))
		self.assertEqual(self.issues(), {})

	def test_a_forum_whose_tag_and_alert_channel_are_gone(self) :
		ForumTransactions().add(FORUM, GUILD, "help")
		ForumTransactions().set_settings(FORUM, solved_tag_id=GONE, sla_hours=4)
		self.on(Modules.FORUMS)
		found = self.issues()
		self.assertIn("/forum solved", found["Forum help"])
		self.assertIn("/config channels", found["Late replies"])

	def test_a_channel_setting(self) :
		self.on(Modules.FORUMS)
		log = lambda : next(check for check in self.audit().checks if check.key == ConfigMapping.CLEANUP_LOG)
		self.assertEqual((log().status, log().is_issue), (NOT_SET, False))
		self.setting(ConfigMapping.CLEANUP_LOG, GENERAL)
		self.assertEqual(log().status, OK)
		self.take(GENERAL, "attach_files")
		self.assertEqual((log().status, log().missing), (MISSING, ("attach_files",)))
		self.setting(ConfigMapping.CLEANUP_LOG, GONE)
		self.assertEqual((log().status, log().is_issue), (ERROR, True))
		self.assertIn("no longer exists", log().text)

	def test_automod(self) :
		self.use(ALL & ~bits("moderate_members"))
		self.on(Modules.AUTOMOD)
		AutoModRuleTransactions().add(GUILD, rule_type="invites", settings="{}", action=Action.DELETE)
		self.assertEqual(self.issues(), {})
		AutoModRuleTransactions().add(GUILD, rule_type="invites", settings="{}", action=Action.TIMEOUT, duration=60)
		self.assertIn("automod rules", self.issues()["Timeout Members"])

	def test_safety_names_the_staff_roles_that_anti_nuke_cannot_take(self) :
		self.guild.get_role(HIGH)._permissions = bits("ban_members")
		self.server.add_member(5001, [HIGH])
		self.on(Modules.SAFETY)
		self.assertNotIn("Anti-nuke", self.issues())
		self.setting(ConfigMapping.ANTINUKE_ENABLED, "ENABLED")
		self.assertIn(f"<@&{HIGH}>", self.issues()["Anti-nuke"])

	def test_a_channel_panic_mode_cannot_lock_is_no_problem_but_one_for_raids_is(self) :
		self.on(Modules.SAFETY)
		self.take(GENERAL, "manage_roles")
		found = self.audit()
		self.assertEqual(found.issues(), [])
		self.assertIn(GENERAL, [check.channel.id for check in found.checks if check.title == "Panic mode"])
		self.setting(ConfigMapping.RAID_ENABLED, "ENABLED")
		self.assertIn("/raid channel", self.issues()["Raid detection"])
		self.setting(ConfigMapping.RAID_CHANNELS, str(GENERAL))
		self.assertIn(f"<#{GENERAL}>", self.issues()["Raid detection"])

	def test_logging(self) :
		self.use(ALL & ~bits("view_audit_log"))
		self.on(Modules.LOGGING)
		found = self.issues()
		self.assertIn("View Audit Log", found)
		self.assertIn("/logging channel", found["Logs"])
		self.setting(ConfigMapping.LOG_CHANNEL, GENERAL)
		self.assertNotIn("Logs", self.issues())

	def test_moderation(self) :
		self.on(Modules.MODERATION)
		self.staff_group()
		self.assertEqual(self.issues(), {})
		self.guild._roles.pop(MOD_ROLE)
		self.assertIn("/staff group add", self.issues()["Staff groups"])

	def test_roles(self) :
		panel = RolePanelTransactions().create(GUILD, channel_id=GENERAL, message_id=5, title="Pick", style="buttons",
		                                       mode="normal", created_by=ADMIN)
		RolePanelTransactions().put_option(panel.id, HIGH, label="High")
		self.on(Modules.ROLES)
		found = self.audit().issues()
		self.assertEqual([(check.kind, check.title, check.role.id) for check in found], [(ROLE, "Role panel Pick", HIGH)])
		self.take(GENERAL, "embed_links")
		self.assertIn(CHANNEL, [check.kind for check in self.audit().issues()])

	def test_automation(self) :
		AutoresponderTransactions().add(GUILD, "hello", match_type="contains", pattern="hi", reply="Hi", channels=str(GENERAL))
		self.on(Modules.AUTOMATION)
		self.assertEqual(self.issues(), {})
		self.take(GENERAL, "send_messages")
		self.assertIn("Send Messages", self.issues()["Autoresponder hello"])

	def test_engagement(self) :
		CountingTransactions().add(GENERAL, GUILD, "reset", None)
		self.setting(ConfigMapping.SUGGESTION_FORUM, FORUM)
		self.setting(ConfigMapping.STARBOARD_CHANNEL, GONE)
		self.on(Modules.ENGAGEMENT)
		self.assertEqual(list(self.issues()), ["Starboard"])
		self.take(GENERAL, "add_reactions")
		self.take(FORUM, "manage_threads")
		self.assertEqual(set(self.issues()), {"Counting general", "Suggestions", "Starboard"})

	def test_boosts(self) :
		self.setting(ConfigMapping.BOOST_PERK_ROLES, str(HIGH))
		self.setting(ConfigMapping.BOOST_THANKS_CHANNEL, GENERAL)
		self.take(GENERAL, "send_messages")
		self.on(Modules.BOOSTS)
		self.assertEqual(set(self.issues()), {"Booster roles", "Boost messages"})

	def test_ready_made_roles_for_boosters(self) :
		self.setting(ConfigMapping.BOOST_READY_ROLES, str(HIGH))
		self.on(Modules.BOOSTS)
		self.assertIn("Booster roles", self.issues())

	def test_boosters_own_roles(self) :
		self.on(Modules.BOOSTS)
		self.setting(ConfigMapping.BOOST_ROLE_ANCHOR, "999")  # a role that was deleted
		self.assertEqual(self.issues(), {}, "nobody uses it")
		self.setting(ConfigMapping.BOOST_OWN_ROLES, "ENABLED")
		self.assertIn("/boost setup", self.issues()["Booster roles"])

	def test_the_weekly_digest(self) :
		self.on(Modules.ANALYTICS)
		self.assertEqual(self.issues(), {})
		self.setting(ConfigMapping.DIGEST_CHANNEL, GENERAL)
		self.assertEqual(self.issues(), {})
		self.take(GENERAL, "send_messages")
		self.assertIn("Send Messages", self.issues()["Weekly digest"])

	def test_tickets(self) :
		self.guild.get_role(MOD_ROLE)._permissions |= bits("view_channel", "send_messages_in_threads")
		TicketTransactions().add_type(GUILD, name="Help", staff_role_id=MOD_ROLE, mode="thread", parent_id=GENERAL)
		self.on(Modules.TICKETS)
		self.assertEqual(self.issues(), {})
		self.take(GENERAL, "create_private_threads")
		self.assertIn("Create Private Threads", self.issues()["Tickets Help"])

	def test_feeds(self) :
		FeedTransactions().add(server_id=GUILD, channel_id=GENERAL, source="rss", name="News", address="https://example.com")
		self.on(Modules.FEEDS)
		self.assertEqual(self.issues(), {})
		self.take(GENERAL, "embed_links")
		self.assertIn("Embed Links", self.issues()["Feed News"])

	def test_utility(self) :
		with patch.object(Sticky, "for_guild", return_value=[SimpleNamespace(channel_id=GENERAL, embed_id=None)]) :
			self.on(Modules.UTILITY)
			self.assertEqual(self.issues(), {})
			self.take(GENERAL, "read_message_history")
			self.assertIn("Read Message History", self.issues()["Sticky message general"])
		self.use(ALL & ~bits("manage_nicknames"))
		self.setting(ConfigMapping.AFK_NICKNAME, "ENABLED")
		self.assertIn("Manage Nicknames", self.issues())


class TestPrivacy(CheckCase) :
	"""A result about a channel that someone can't see is only counted."""

	def setUp(self) :
		super().setUp()
		self.on(Modules.FEEDS)
		FeedTransactions().add(server_id=GUILD, channel_id=STAFF_ROOM, source="rss", name="Secret", address="https://example.com")
		self.server.set(STAFF_ROOM, HIDDEN | {
			Target(Overrides.ROLE, BOT_ROLE) : Override(allow=SEE, deny=bits("embed_links"))})

	@staticmethod
	def text(report) -> str :
		return str([embed.to_dict() for embed in report])

	def test_someone_who_can_see_it_gets_the_details(self) :
		self.assertIn(f"<#{STAFF_ROOM}>", self.text(configsetup.embeds(self.audit(MOD))))

	def test_someone_who_cannot_only_gets_a_number(self) :
		found = self.audit(OTHER)
		text = self.text(configsetup.embeds(found))
		for secret in (str(STAFF_ROOM), "staff-room", "Secret") :
			self.assertNotIn(secret, text)
		self.assertEqual((found.hidden, found.issue_count), ({Modules.FEEDS : 1}, 1))
		self.assertIn("1 problem in channels", text)

	def test_a_channel_in_the_text_counts_too(self) :
		registry = {"CORE" : [lambda guild : [Check(ROLE, "Other", ERROR, f"See <#{GENERAL}> and <#{STAFF_ROOM}>")]]}
		with patch.object(PermissionChecks, "_registry", registry) :
			self.assertEqual(self.audit(OTHER).checks, [])
			self.assertEqual(len(self.audit(MOD).checks), 1)

	def test_a_private_thread_needs_manage_threads(self) :
		thread = SimpleNamespace(parent=1, owner_id=0, is_private=lambda : True,
		                         permissions_for=lambda member : SimpleNamespace(view_channel=True, manage_threads=member == 2))
		with patch.object(discord, "Thread", SimpleNamespace) :
			self.assertEqual([configsetup._sees(SimpleNamespace(id=5), thread)], [False])
			thread.owner_id = 5
			self.assertTrue(configsetup._sees(SimpleNamespace(id=5), thread))

	def test_the_dashboard_hides_what_one_of_its_users_cannot_see(self) :
		"""It doesn't always say who is looking. Admins see everything; Members have Manage Server but not the staff room."""
		self.assertIn("staff-room", str(configsetup.audit_permissions(self.guild)))
		self.guild.get_role(MEMBERS)._permissions |= bits("manage_guild")
		answer = configsetup.audit_permissions(self.guild)
		self.assertNotIn("staff-room", str(answer))
		self.assertNotIn(str(STAFF_ROOM), str(answer))
		self.assertEqual((answer["ok"], answer["issue_count"], answer["hidden_issues"]), (False, 1, 1))
		self.assertIn("staff-room", str(configsetup.audit_permissions(self.guild, ADMIN)))
		self.assertNotIn("staff-room", str(configsetup.audit_permissions(self.guild, OTHER)))
		self.assertNotIn("staff-room", str(configsetup.audit_permissions(self.guild, 123456)))


class TestDangerousRoles(CheckCase) :

	def test_every_role_with_one_and_its_members(self) :
		self.server.add_member(5001, [ADMINS])
		found = {role.role.id : role for role in powerful_roles(self.guild)}
		self.assertEqual(found[ADMINS].members, len(self.guild.get_role(ADMINS).members))
		self.assertGreater(found[ADMINS].members, 1)
		self.assertIn("administrator", found[ADMINS].permissions)
		self.assertNotIn(MEMBERS, found)
		for name in DANGEROUS_PERMISSIONS :
			with self.subTest(name) :
				self.guild.get_role(MEMBERS)._permissions = bits(name)
				self.assertIn(MEMBERS, [role.role.id for role in powerful_roles(self.guild)])

	def test_everyone_counts_the_whole_server(self) :
		self.guild.default_role._permissions |= bits("mention_everyone", "manage_webhooks")
		self.guild._member_count = 321
		found = powerful_roles(self.guild)[-1]
		self.assertEqual(found.members, 321)
		self.assertTrue(found.text.startswith("**Everyone**"))

	def test_the_check_lists_them_all_and_anti_nuke_the_first(self) :
		for i in range(60) :
			self.guild._add_role(discord.Role(guild=self.guild, state=self.server.state, data=self.server.role(
				8000 + i, f"Power {i}", 10 + i, bits("manage_roles"))))
		text = "\n".join(field.value for embed in configsetup.embeds(self.audit()) for field in embed.fields)
		for i in range(60) :
			self.assertIn(f"<@&{8000 + i}>", text)
		short = describe_roles(self.guild, 10)
		self.assertEqual(len(short), 11)
		self.assertIn("/config permissioncheck", short[-1])


class TestReport(CheckCase) :

	async def run_command(self, user_id=OWNER) :
		interaction = self.interaction(user_id)
		sent = []
		interaction.followup.send = AsyncMock(side_effect=lambda **options : sent.append(options))
		await self.cog.permissioncheck.callback(self.cog, interaction)
		interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
		self.assertTrue(all(options["ephemeral"] for options in sent))
		return [options["embed"] for options in sent]

	async def test_the_command(self) :
		self.use(ALL & ~bits("manage_threads"))
		report = await self.run_command()
		self.assertEqual(report[0].title, "Permissions Check (server)")
		self.assertEqual(report[0].colour.value, configsetup.RED)
		names = {field.name : field.value for field in report[0].fields}
		self.assertIn("Manage Threads", names["Missing on the server"])
		self.assertIn("Server Settings", names["How to fix"])

	async def test_green_when_all_is_well(self) :
		self.assertEqual((await self.run_command())[0].colour.value, configsetup.GREEN)

	def test_it_is_for_manage_server(self) :
		command = self.cog.permissioncheck
		with self.assertRaises(discord.app_commands.MissingPermissions) :
			command.checks[0](SimpleNamespace(permissions=discord.Permissions.none()))
		self.assertTrue(command.checks[0](SimpleNamespace(permissions=discord.Permissions(manage_guild=True))))

	def test_a_long_report_fits(self) :
		def many(guild) :
			for i in range(300) :
				yield Check(CHANNEL, "x" * 400, ERROR, "y" * 3000)
				yield Check(CHANNEL, f"Setting {i}", NOT_SET, "z" * 90, optional=True)
				yield Check(CHANNEL, "Panic mode", ERROR, f"{i} no", optional=True)

		with patch.object(PermissionChecks, "_registry", {"CORE" : [many]}) :
			report = configsetup.embeds(self.audit())
		for embed in report :
			self.assertLessEqual(len(embed), 6000)
			self.assertLessEqual(len(embed.fields), 25)
			for field in embed.fields :
				self.assertTrue(0 < len(field.name) <= 256 and 0 < len(field.value) <= 1024)
		self.assertLess(len(report), 30)


class TestFromTheDashboard(CheckCase) :
	"""The check that posts in Discord: in the staff's channel, or to the owner."""

	def setUp(self) :
		super().setUp()
		self.posted, self.dms = [], []
		for target, seen in ((discord.TextChannel, self.posted), (discord.Member, self.dms)) :
			patcher = patch.object(target, "send", AsyncMock(side_effect=lambda seen=seen, **options : seen.append(options)))
			patcher.start()
			self.addCleanup(patcher.stop)

	async def test_in_the_moderation_log(self) :
		self.setting(ConfigMapping.AUTOMOD_LOG, STAFF_ROOM)
		self.assertTrue(await configsetup.check_and_report(self.guild))
		self.assertTrue(self.posted)
		self.assertEqual(self.dms, [])

	async def test_never_where_everyone_reads(self) :
		self.setting(ConfigMapping.AUTOMOD_LOG, GENERAL)
		self.assertTrue(await configsetup.check_and_report(self.guild))
		self.assertEqual(self.posted, [])
		self.assertTrue(self.dms)

	async def test_a_dm_has_names_instead_of_mentions(self) :
		self.on(Modules.FEEDS)
		FeedTransactions().add(server_id=GUILD, channel_id=GENERAL, source="rss", name="News", address="https://example.com")
		self.take(GENERAL, "embed_links")
		await configsetup.check_and_report(self.guild)
		text = str([options["embed"].to_dict() for options in self.dms])
		self.assertIn("#general", text)
		self.assertNotIn("<#", text)
		self.assertNotIn("<@&", text)

	async def test_it_never_raises(self) :
		with patch.object(configsetup, "audit", side_effect=RuntimeError), self.assertLogs(level="ERROR") :
			self.assertFalse(await configsetup.check_and_report(self.guild))

	def test_the_dashboard_gets_ageverifiers_keys(self) :
		self.use(ALL & ~bits("manage_roles"))
		self.on(Modules.ROLES, Modules.FEEDS)
		FeedTransactions().add(server_id=GUILD, channel_id=GENERAL, source="rss", name="News", address="https://example.com")
		self.take(GENERAL, "embed_links")
		answer = configsetup.audit_permissions(self.guild)
		self.assertLessEqual({"guild", "ok", "issue_count", "channels", "roles", "docs"}, set(answer))
		self.assertEqual(answer["issue_count"], len(self.audit().issues()))
		check = next(check for check in answer["channels"]["checks"] if check["title"] == "Feed News")
		self.assertEqual((check["status"], check["channel_id"], check["channel_name"], check["module"]),
		                 (ERROR, str(GENERAL), "general", "Feeds"))
		self.assertNotIn("<#", check["message"])
		self.assertFalse(answer["roles"]["manage_roles"]["granted"])
		self.assertIn(str(ADMINS), [role["id"] for role in answer["dangerous_roles"]])


if __name__ == "__main__" :
	unittest.main()
