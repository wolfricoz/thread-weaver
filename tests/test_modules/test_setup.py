"""Tests for guided setup (classes/setup/, views/setup/, /setup, api/autosetup.py, overhaul item 11-4).

Each preset switches on its modules and saves their settings through the write paths of the commands; the dashboard can
be used instead; and the permission check runs at the end. Runs against the test database; Discord is stubbed.
"""
import asyncio
import json
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database

# Importing the cogs runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.automation.common import Refused  # noqa: E402
from classes.automod import Rules  # noqa: E402
from classes.analytics import Digest  # noqa: E402
from classes.boosts import ReadyRoles  # noqa: E402
from classes.kernel import Modules, ServerTime, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging.LogRouter import LogRouter  # noqa: E402
from classes.safety import AntiNuke, Panic, RaidDetection, Settings  # noqa: E402
from classes.setup import Setup, steps  # noqa: E402
from classes.setup.steps import CHOICE, STEPS, SWITCH  # noqa: E402
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions  # noqa: E402
from database.transactions.CountingTransactions import CountingTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from database.transactions.NetworkTransactions import NetworkTransactions  # noqa: E402
from database.transactions.RoleSyncTransactions import RoleSyncTransactions  # noqa: E402
from database.transactions.StaffScopeTransactions import StaffScopeTransactions  # noqa: E402
from database.transactions.TicketTransactions import TicketTransactions  # noqa: E402
from modules.Setup import SetupCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from tests.test_modules.api_helpers import BOT, BOT_ROLE, CATEGORY, FORUM, GUILD, MEMBER, NOWHERE, OTHER, OTHER_ROLE, \
	OTHER_TEXT, OWNER, ROLE, STAFF, STAFF_ROLE, SetupApiTestCase, SetupApiTests, TEXT, channel  # noqa: E402
from views.setup.SetupLayout import SetupLayout, open_setup  # noqa: E402
from views.v2.OnboardingLayout import OnboardingLayout  # noqa: E402

DASHBOARD = "https://dashboard.example"
PATH = f"/config/{GUILD}/autosetup"
MENUS = (discord.ui.Select, discord.ui.RoleSelect, discord.ui.ChannelSelect)


class TestSteps(unittest.TestCase) :
	"""The list of steps itself."""

	def test_every_module_has_a_step(self) :
		"""A new module needs a line in classes/setup/steps.py, also when there is nothing to ask."""
		self.assertEqual(set(STEPS), {module.name for module in Modules.switchable()})

	def test_a_forgotten_step_doesnt_break_setup(self) :
		with patch.dict(STEPS) :
			del STEPS[Modules.UTILITY]
			self.assertEqual(steps.of(Modules.UTILITY).questions, ())

	def test_the_menus_fit(self) :
		self.assertLessEqual(len(Modules.switchable()), 25)
		for name, step in STEPS.items() :
			self.assertLessEqual(len(step.questions), 4, name)
			for question in step.questions :
				self.assertLessEqual(question.most, 25)
				self.assertLessEqual(len(question.options), 25)
				self.assertTrue(question.save or step.together, f"{name} {question.key} is never saved")

	def test_presets(self) :
		chosen = {preset.name : set(preset.modules) for preset in Setup.PRESETS.values()}
		self.assertEqual(chosen, {
			"forum_community" : {Modules.FORUMS, Modules.AUTOMOD, Modules.LOGGING},
			"safety"          : {Modules.MODERATION, Modules.AUTOMOD, Modules.SAFETY, Modules.LOGGING},
			"everything"      : {module.name for module in Modules.switchable()}})

	def test_two_questions_with_the_same_key(self) :
		with self.assertRaises(ValueError), patch.dict(STEPS) :
			steps.step(Modules.UTILITY, "", (steps.MODERATION_LOG, steps.MODERATION_LOG))


class SetupTestCase(SetupApiTestCase) :
	"""A server with every module off."""

	def setUp(self) :
		super().setUp()
		self.switch_modules(False, GUILD)
		Rules.forget(GUILD)
		self.addCleanup(Rules.forget, GUILD)
		env = patch.dict(os.environ, {"DASHBOARD_URL" : DASHBOARD})
		env.start()
		self.addCleanup(env.stop)
		self.owner, self.staff = self.guild.get_member(OWNER), self.guild.get_member(STAFF)
		for guild in (self.guild, self.other) :
			guild.premium_subscribers, guild.premium_subscription_count, guild.premium_tier = [], 0, 0
			guild.self_role = guild.get_role(BOT_ROLE + (0 if guild is self.guild else 1000))
			for where in guild.channels :
				where.is_news = lambda : False
				where.send = AsyncMock(return_value=SimpleNamespace(id=777, jump_url="https://discord.com/x"))
			for mentionable in guild.roles :
				mentionable.mentionable = True

	def let_staff_in(self) :
		"""The staff role can read and answer tickets in the text channel."""
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions.all() \
			if who.id in (OWNER, BOT, STAFF_ROLE) else discord.Permissions.none()

	def on(self) :
		return {module.name for module in Modules.switchable() if Modules.is_enabled(GUILD, module.name)}


class Screen :
	"""Drives the layout as a member's clicks would."""

	def __init__(self, member) :
		self.layout = SetupLayout(member)
		self.member = member

	def interaction(self, user=None) :
		done = MagicMock(return_value=False)
		response = SimpleNamespace(is_done=done, send_message=AsyncMock(), edit_message=AsyncMock(), send_modal=AsyncMock())
		response.defer = AsyncMock(side_effect=lambda : done.configure_mock(return_value=True))
		return SimpleNamespace(user=user or self.member, guild=self.member.guild, guild_id=GUILD, response=response,
		                       followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())

	@property
	def text(self) :
		return "\n".join(item.content for item in self.layout.walk_children() if isinstance(item, discord.ui.TextDisplay))

	@property
	def buttons(self) :
		return {item.label : item for item in self.layout.walk_children() if isinstance(item, discord.ui.Button)}

	@property
	def menus(self) :
		return [item for item in self.layout.walk_children() if isinstance(item, MENUS)]

	async def click(self, label) :
		interaction = self.interaction()
		await self.buttons[label].callback(interaction)
		return interaction

	async def pick(self, place, *values) :
		"""Picks in the menu at this place on the screen: values, or objects with an ID."""
		menu, interaction = self.menus[place], self.interaction()
		with patch.object(type(menu), "values", list(values)) :
			await menu.callback(interaction)
		return interaction


class TestLayout(SetupTestCase) :

	def test_forum_community_from_start_to_end(self) :
		"""The way a new server goes."""
		text, forum = self.guild.get_channel(TEXT), self.guild.get_channel(FORUM)

		async def go() :
			screen = Screen(self.owner)
			await screen.click("Forum community")
			self.assertEqual(self.on(), set(), "nothing is on before it was shown")
			for label in ("Forums", "Automod", "Logging") :
				self.assertIn(f"**{label}**", screen.text)
			await screen.click("Switch on and continue")
			self.assertEqual(self.on(), {Modules.FORUMS, Modules.AUTOMOD, Modules.LOGGING})
			self.assertIn("Forums (1 of 3)", screen.text)
			await screen.pick(0, forum)
			self.assertEqual(ForumTransactions().get_all(GUILD), [], "nothing is saved before the button")
			await screen.click("Save and continue")
			self.assertIn("Logging (2 of 3)", screen.text)
			await screen.pick(0, text)
			await screen.click("Save and continue")
			self.assertIn("Automod (3 of 3)", screen.text)
			self.assertIn("Phishing links**: delete the message and time out for 1 day", screen.text, "seen before it's on")
			await screen.pick(0, "phishing", "flood")
			await screen.click("Save and continue")
			self.assertIn("Time zone", screen.text)
			change = await screen.click("Change it")
			modal = change.response.send_modal.call_args.args[0]
			with patch.object(discord.ui.TextInput, "value", "amsterdam") :
				end = screen.interaction()
				await modal.on_submit(end)
			return screen, end

		screen, end = asyncio.run(go())
		self.assertEqual([row.id for row in ForumTransactions().get_all(GUILD)], [FORUM])
		self.assertEqual(LogRouter.channel_id(GUILD, ConfigMapping.LOG_CHANNEL), TEXT)
		self.assertEqual({row.rule_type for row in AutoModRuleTransactions().for_server(GUILD)}, {"phishing", "flood"})
		self.assertEqual(ServerTime.zone_name(GUILD), "Europe/Amsterdam")
		self.assertIn("Setup is done", screen.text)
		self.assertIn("These automod rules are on now", screen.text)
		sent = [call.kwargs for call in end.followup.send.call_args_list]
		self.assertIn("Permissions Check", sent[0]["embed"].title)
		self.assertTrue(all(message["ephemeral"] for message in sent))
		self.assertFalse(Queue().empty(), "the changes are logged")

	def test_modules_picked_one_by_one(self) :
		async def go() :
			screen = Screen(self.owner)
			await screen.pick(0, Modules.ANALYTICS, Modules.UTILITY)
			await screen.click("Switch on and continue")
			self.assertIn("Analytics (1 of 1)", screen.text, "Utility has nothing to ask")
			await screen.click("Skip")
			self.assertIn("Time zone", screen.text)
			await screen.click("Keep UTC")
			return screen

		screen = asyncio.run(go())
		self.assertEqual(self.on(), {Modules.ANALYTICS, Modules.UTILITY})
		self.assertIsNone(Digest.channel_id(GUILD))
		self.assertIn("/sticky", screen.text)

	def test_back_and_stopping_early(self) :
		async def go() :
			screen = Screen(self.owner)
			await screen.click("Everything")
			await screen.click("Back")
			self.assertIn("Start with a set", screen.text)
			self.assertEqual(self.on(), set())
			await screen.click("Everything")
			await screen.click("Switch on and continue")
			end = await screen.click("Finish now")
			end.followup.send.assert_called()
			return screen

		self.assertIn("Setup is done", asyncio.run(go()).text)
		self.assertEqual(self.on(), {module.name for module in Modules.switchable()})

	def test_the_dashboard_is_on_every_page(self) :
		async def go() :
			screen, seen = Screen(self.owner), 0
			self.assertEqual(screen.buttons["Do this on the dashboard"].url, DASHBOARD)
			await screen.click("Everything")
			await screen.click("Switch on and continue")
			while "Skip" in screen.buttons :
				self.assertEqual(screen.buttons["Do this on the dashboard"].url, DASHBOARD)
				self.assertLess(screen.layout.content_length(), 4000)
				json.dumps(screen.layout.to_components())
				self.assertNotIn("…", screen.text, "a text was cut off")
				self.assertLessEqual(screen.layout.total_children_count, 40)
				seen += 1
				await screen.click("Skip")
			return seen

		self.assertEqual(asyncio.run(go()), sum(bool(step.questions) for step in STEPS.values()))

	def test_without_a_dashboard(self) :
		with patch.dict(os.environ) :
			os.environ.pop("DASHBOARD_URL")
			async def go() :
				return Screen(self.owner).buttons
			self.assertNotIn("Do this on the dashboard", asyncio.run(go()))

	def test_what_goes_on_by_itself_is_shown_first(self) :
		Rules.add(GUILD, "flood", Rules.read_settings("flood", {}))
		Settings.save(GUILD, ConfigMapping.ANTINUKE_ENABLED, "ENABLED")

		async def go() :
			screen = Screen(self.owner)
			await screen.click("Safety")
			return screen

		screen = asyncio.run(go())
		self.assertIn("These go on at once", screen.text)
		self.assertIn("anti-nuke, which you had on before", screen.text)
		self.assertIn("Flood (delete the message)", screen.text)
		self.assertEqual(self.on(), set())

	def test_what_other_modules_go_on_with(self) :
		ForumTransactions().add(FORUM, GUILD, "help")
		CountingTransactions().add(TEXT, GUILD, "reset", None)
		schedule = SimpleNamespace(enabled=True)
		with patch("classes.setup.steps.LockScheduleTransactions") as locks, \
				patch("classes.setup.steps.AutoresponderTransactions") as answers, \
				patch("classes.setup.steps.EscalationTransactions") as punishments :
			locks.return_value.for_server.return_value = answers.return_value.for_server.return_value = [schedule]
			punishments.return_value.for_server.return_value = [schedule, schedule]
			lines = "\n".join(Setup.starts(self.guild, Setup.PRESETS["everything"].modules))
		for part in ("1 forum, such as", "counting in 1 channel", "1 schedule for locking", "1 autoresponder", "2 automatic punishments",
		             "the checks you set with `/forum`") :
			self.assertIn(part, lines)
		self.switch_modules(True, GUILD)
		self.assertEqual(Setup.starts(self.guild, Setup.PRESETS["everything"].modules), [], "they are going on already")

	def test_what_a_network_and_staff_mode_go_on_with(self) :
		network = NetworkTransactions().create("Shops", OWNER, GUILD, OWNER)
		NetworkTransactions().add_member(network.id, OTHER, OWNER)
		self.assertEqual(Setup.starts(self.guild, [Modules.NETWORKS]), [], "without role pairs nothing happens to members")
		RoleSyncTransactions().add(network.id, ROLE, OTHER, OTHER_ROLE, OWNER)
		self.assertIn("1 synced role from this server", Setup.starts(self.guild, [Modules.NETWORKS])[0])
		self.switch_modules(False, OTHER)
		self.assertIn("giving members 1 synced role", Setup.starts(self.other, [Modules.NETWORKS])[0])
		ConfigData().add_key(GUILD, ConfigMapping.STAFFMODE_ENABLED, "ENABLED", overwrite=True)
		self.assertIn("staff mode, which you had on before", Setup.starts(self.guild, [Modules.SAFETY])[0])

	def test_only_the_owner_is_asked_about_what_only_they_may(self) :
		async def go(member) :
			screen = Screen(member)
			await screen.pick(0, Modules.SAFETY, Modules.MODERATION)
			await screen.click("Switch on and continue")
			shown = [screen.text]
			await screen.click("Skip")
			return shown + [screen.text]

		safety, moderation = asyncio.run(go(self.staff))
		self.assertIn("**Anti-nuke**: Only the server owner can set this.", safety)
		self.assertNotIn("### Anti-nuke", safety)
		self.assertIn("### Raid detection", safety)
		self.assertIn("**Moderator roles**: Only the server owner", moderation)
		self.switch_modules(False, GUILD)
		safety, moderation = asyncio.run(go(self.owner))
		self.assertIn("### Anti-nuke", safety)
		self.assertIn("Channels deleted, 3 or more: take their roles", safety)
		self.assertIn("only you and members with a staff role are staff", moderation)

	def test_a_page_nobody_here_may_answer_is_a_remark(self) :
		StaffScopeTransactions().set_role(GUILD, ROLE, "admin", commands="cases.warn", channels=None)
		StaffScopes.clear_cache()

		async def go() :
			screen = Screen(self.staff)
			await screen.pick(0, Modules.BOOSTS)
			await screen.click("Switch on and continue")
			self.assertIn("Time zone", screen.text)
			await screen.click("Keep UTC")
			return screen.text

		self.assertIn("You need to be allowed to set up booster perks", asyncio.run(go()))

	def test_a_refused_answer_stays_on_the_page(self) :
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions.none()

		async def go() :
			screen = Screen(self.owner)
			await screen.pick(0, Modules.LOGGING)
			await screen.click("Switch on and continue")
			await screen.pick(0, self.guild.get_channel(TEXT))
			await screen.click("Save and continue")
			self.assertIn("❌ I need **View Channel**", screen.text)
			self.assertIn("Logging (1 of 1)", screen.text)
			await screen.pick(0, SimpleNamespace(id=NOWHERE))
			await screen.click("Save and continue")
			self.assertIn("I can't find what you picked", screen.text)

		asyncio.run(go())
		self.assertIsNone(LogRouter.channel_id(GUILD, ConfigMapping.LOG_CHANNEL))

	def test_a_time_zone_that_doesnt_exist(self) :
		async def go() :
			screen = Screen(self.owner)
			await screen.pick(0, Modules.UTILITY)
			await screen.click("Switch on and continue")
			await screen.layout.save_zone(screen.interaction(), "argentina")
			return screen.text

		text = asyncio.run(go())
		self.assertIn("I don't know that time zone", text)
		self.assertIn("America/Argentina/", text)

	def test_only_the_runner_while_still_allowed(self) :
		async def go() :
			screen = Screen(self.staff)
			for user, allowed in ((self.staff, True), (self.owner, False)) :
				interaction = screen.interaction(user)
				self.assertEqual(await screen.layout.interaction_check(interaction), allowed)
				self.assertEqual(interaction.response.send_message.called, not allowed)
			self.staff.guild_permissions = discord.Permissions.none()
			self.assertFalse(await screen.layout.interaction_check(screen.interaction(self.staff)))

		asyncio.run(go())

	def test_a_second_click_while_saving(self) :
		async def go() :
			screen = Screen(self.owner)
			await screen.pick(0, Modules.TICKETS)
			await screen.click("Switch on and continue")
			await screen.pick(0, self.guild.get_channel(TEXT))
			await screen.pick(1, self.guild.get_role(STAFF_ROLE))
			await asyncio.gather(screen.click("Save and continue"), screen.click("Save and continue"))

		async def slow(**_) :
			await asyncio.sleep(0.05)
			return SimpleNamespace(id=777, jump_url="https://discord.com/x")

		self.let_staff_in()
		self.guild.get_channel(TEXT).send = AsyncMock(side_effect=slow)
		with patch("classes.tickets.Panels.render", return_value={}) :
			asyncio.run(go())
		self.assertEqual(len(TicketTransactions().panels(GUILD)), 1)


class TestSaving(SetupTestCase) :

	def save(self, by, module, **answers) :
		Modules.set_enabled(GUILD, module, True)
		return asyncio.run(Setup.save(by, module, answers))

	def test_anti_nuke_is_only_for_the_owner(self) :
		saved = self.save(self.staff, Modules.SAFETY, antinuke=True, alerts=[self.guild.get_channel(TEXT)], raid=True)
		self.assertEqual(set(saved.refused), {"antinuke", "alerts"})
		self.assertFalse(AntiNuke.is_on(GUILD))
		self.assertTrue(RaidDetection.is_on(GUILD))
		self.assertEqual(self.save(self.owner, Modules.SAFETY, antinuke=True).refused, {})
		self.assertTrue(AntiNuke.is_on(GUILD))

	def test_safety(self) :
		places = [self.guild.get_channel(TEXT), self.guild.get_channel(CATEGORY)]
		self.assertEqual(self.save(self.owner, Modules.SAFETY, raid_channels=places, alerts=places[:1]).refused, {})
		self.assertEqual([where.id for where in RaidDetection.channels(self.guild)], [TEXT, CATEGORY])
		self.assertFalse(RaidDetection.is_on(GUILD), "nobody switched it on")
		self.assertEqual(self.save(self.owner, Modules.SAFETY, raid_channels=places).refused, {}, "what is set stays quiet")

	def test_staff_groups(self) :
		role = self.guild.get_role(STAFF_ROLE)
		self.assertEqual(set(self.save(self.staff, Modules.MODERATION, moderators=[role]).refused), {"moderators"})
		self.assertEqual(StaffScopes.groups(GUILD), ())
		saved = self.save(self.owner, Modules.MODERATION, moderators=[role], log=[self.guild.get_channel(TEXT)])
		self.assertIn("first staff group", saved.notes[0])
		self.assertEqual([(g.role_id, g.name) for g in StaffScopes.groups(GUILD)], [(STAFF_ROLE, "moderator")])
		self.assertEqual(LogRouter.channel_id(GUILD, ConfigMapping.AUTOMOD_LOG), TEXT)

	def test_engagement_boosts_and_digest(self) :
		text, forum = self.guild.get_channel(TEXT), self.guild.get_channel(FORUM)
		self.assertEqual(self.save(self.owner, Modules.ENGAGEMENT, counting=[text], suggestions=[forum], starboard=[text]).refused, {})
		self.assertEqual([row.channel_id for row in CountingTransactions().for_server(GUILD)], [TEXT])
		for module, key in ((Modules.BOOSTS, "thanks"), (Modules.ANALYTICS, "digest")) :
			self.assertEqual(self.save(self.owner, module, **{key : [text]}).refused, {})
		self.assertEqual(Digest.channel_id(GUILD), TEXT)
		for module in (Modules.ENGAGEMENT, Modules.BOOSTS, Modules.ANALYTICS) :
			for question in STEPS[module].questions :
				if question.key == "ready" :
					continue
				self.assertEqual(question.current(self.guild), [FORUM if question.key == "suggestions" else TEXT], question.key)

	def test_roles_for_boosters_to_pick(self) :
		role, = roles = [self.guild.get_role(ROLE)]
		self.guild.premium_subscribers = []
		self.assertEqual(self.save(self.owner, Modules.BOOSTS, ready=roles).refused, {})
		self.assertEqual(ReadyRoles.roles(self.guild), roles)
		question = next(q for q in STEPS[Modules.BOOSTS].questions if q.key == "ready")
		self.assertEqual(question.current(self.guild), [role.id])

	def test_a_role_that_boosters_cant_pick(self) :
		role = self.guild.get_role(ROLE)
		role._permissions = discord.Permissions(ban_members=True).value
		self.assertIn("too powerful", self.save(self.owner, Modules.BOOSTS, ready=[role]).refused["ready"])
		self.assertEqual(ReadyRoles.roles(self.guild), [])

	def test_tickets(self) :
		text, role = self.guild.get_channel(TEXT), self.guild.get_role(STAFF_ROLE)
		self.let_staff_in()
		self.assertIn("both", self.save(self.owner, Modules.TICKETS, channel=[text]).refused["channel"])
		with patch("classes.tickets.Panels.render", return_value={}) :
			text.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
			self.assertTrue(self.save(self.owner, Modules.TICKETS, channel=[text], role=[role]).refused)
			self.assertEqual((TicketTransactions().panels(GUILD), TicketTransactions().types(GUILD)), ([], []), "taken back")
			text.send.side_effect = None
			saved = self.save(self.owner, Modules.TICKETS, channel=[text], role=[role])
		self.assertEqual(saved.refused, {})
		self.assertIn("private threads", saved.notes[0])
		self.assertEqual([kind.name for kind in TicketTransactions().types(GUILD)], [steps.TICKET_TYPE])
		self.assertEqual(Setup.pages(self.owner, [Modules.TICKETS]), [], "it isn't asked again")

	def test_a_module_that_was_switched_off_meanwhile(self) :
		saved = asyncio.run(Setup.save(self.owner, Modules.LOGGING, {"channel" : [self.guild.get_channel(TEXT)]}))
		self.assertIn("module is off", saved.refused["channel"])

	def test_switching_on_needs_manage_server(self) :
		with self.assertRaises(Refused) :
			Setup.switch_on(self.guild.get_member(MEMBER), [Modules.LOGGING])
		with self.assertRaises(Refused) :
			Setup.set_zone(self.guild.get_member(MEMBER), "Amsterdam")
		with self.assertRaises(Refused) :
			Setup.switch_on(self.owner, ["CORE"])
		self.assertEqual(self.on(), set())

	def test_a_write_that_fails_is_told(self) :
		with patch.object(Modules, "set_enabled"), self.assertRaisesRegex(Refused, "Logging") :
			Setup.switch_on(self.owner, [Modules.LOGGING])

	def test_a_shared_question_is_asked_once(self) :
		pages = Setup.pages(self.owner, [Modules.MODERATION, Modules.AUTOMOD])
		asked = [question for page in pages for question in page.questions]
		self.assertEqual(asked.count(steps.MODERATION_LOG), 1)


class TestCommandAndButtons(SetupTestCase) :

	def test_the_command_needs_manage_server(self) :
		check, = [check for check in SetupCommands.setup.checks if "has_permissions" in check.__qualname__]
		self.assertTrue(check(SimpleNamespace(permissions=discord.Permissions(manage_guild=True))))
		with self.assertRaises(discord.app_commands.MissingPermissions) :
			check(SimpleNamespace(permissions=discord.Permissions(manage_messages=True)))

	def test_the_buttons_of_the_welcome_message(self) :
		"""Messages with these buttons can exist, so the custom_ids can't change."""
		async def go() :
			layout = OnboardingLayout()
			self.assertTrue(layout.is_persistent())
			buttons = {item.custom_id : item for item in layout.walk_children()
			           if isinstance(item, discord.ui.Button) and item.custom_id}
			self.assertEqual(set(buttons), {"onboarding_automatic_setup", "onboarding_manual_setup"})
			bot = MagicMock()
			await SetupCommands(bot).cog_load()
			self.assertIsInstance(bot.add_view.call_args.args[0], OnboardingLayout)
			for button in buttons.values() :
				for member, view in ((self.owner, SetupLayout), (self.guild.get_member(MEMBER), None)) :
					interaction = Screen(member).interaction()
					await button.callback(interaction)
					sent = interaction.response.send_message.call_args
					self.assertTrue(sent.kwargs["ephemeral"])
					self.assertEqual(type(sent.kwargs.get("view")), view or type(None))

		asyncio.run(go())

	def test_not_in_a_dm(self) :
		interaction = SimpleNamespace(guild=None, response=SimpleNamespace(send_message=AsyncMock()))
		asyncio.run(open_setup(interaction))
		self.assertNotIn("view", interaction.response.send_message.call_args.kwargs)


class TestApi(SetupApiTests, SetupTestCase) :
	ROUTERS = ("autosetup_router",)
	CALLS = [("GET", PATH, None), ("POST", PATH, {"preset" : "safety"})]
	FOREIGN = [("POST", PATH, {"modules" : ["LOGGING"], "answers" : {"LOGGING" : {"channel" : [OTHER_TEXT]}}}),
	           ("POST", PATH, {"modules" : ["MODERATION"], "answers" : {"MODERATION" : {"moderators" : [str(OTHER_ROLE)]}}})]

	def ok(self, method, path, body=None, user=OWNER, status=200) :
		return super().ok(method, path, body, user, status)

	def make_foreign(self) :
		pass

	def foreign_state(self) :
		return self.on(), LogRouter.channel_id(OTHER, ConfigMapping.LOG_CHANNEL), StaffScopes.groups(GUILD)

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_what_is_asked(self) :
		answer = self.ok("GET", PATH, user=STAFF)
		self.assertEqual([preset["name"] for preset in answer["presets"]], list(Setup.PRESETS))
		modules = {module["name"] : module for module in answer["modules"]}
		self.assertEqual(set(modules), {module.name for module in Modules.switchable()})
		safety = {question["key"] : question for question in modules["SAFETY"]["questions"]}
		self.assertEqual((safety["antinuke"]["value"], safety["antinuke"]["refused"]), (False, "Only the server owner can set this."))
		self.assertIsNone(safety["raid"]["refused"])
		self.assertIsNone(re.search(r"\*\*|<[#@]", str(answer)), "no Discord markup")

	def test_a_preset_with_answers(self) :
		answer = self.ok("POST", PATH, {
			"preset"  : "safety", "timezone" : "Amsterdam",
			"answers" : {"LOGGING" : {"channel" : [str(TEXT)]}, "SAFETY" : {"antinuke" : True},
			             "AUTOMOD" : {"rules" : ["phishing"]}, "MODERATION" : {"moderators" : [STAFF_ROLE]}}})
		self.assertEqual(set(answer["switched_on"]), self.on())
		self.assertEqual((answer["refused"], self.on()), ([], set(Setup.PRESETS["safety"].modules)))
		self.assertTrue(AntiNuke.is_on(GUILD))
		self.assertEqual(LogRouter.channel_id(GUILD, ConfigMapping.LOG_CHANNEL), TEXT)
		self.assertEqual([row.rule_type for row in AutoModRuleTransactions().for_server(GUILD)], ["phishing"])
		self.assertEqual(ServerTime.zone_name(GUILD), "Europe/Amsterdam")
		self.assertIn("issue_count", answer["check"])

	def test_a_preset_alone_acts_on_nobody(self) :
		self.ok("POST", PATH, {"preset" : "everything"})
		self.assertFalse(AntiNuke.is_on(GUILD) or RaidDetection.is_on(GUILD) or Panic.state(GUILD))
		self.assertEqual(AutoModRuleTransactions().for_server(GUILD), [])
		self.guild.get_channel(TEXT).send.assert_not_called()

	def test_what_goes_on_by_itself_needs_a_yes(self) :
		Settings.save(GUILD, ConfigMapping.ANTINUKE_ENABLED, "ENABLED")
		self.refused("POST", PATH, {"preset" : "safety"}, status=409, says="anti-nuke")
		self.assertEqual(self.on(), set())
		self.ok("POST", PATH, {"preset" : "safety", "confirmed" : True})
		self.assertTrue(AntiNuke.is_on(GUILD))

	def test_only_the_owner_switches_anti_nuke(self) :
		self.refused("POST", PATH, {"modules" : ["SAFETY"], "answers" : {"SAFETY" : {"antinuke" : True}}}, user=STAFF, status=403,
		             says="Only the server owner")
		self.assertEqual(self.on(), set(), "nothing was changed")

	def test_requests_that_make_no_sense(self) :
		one = {"modules" : ["LOGGING"]}
		for body, says in (
			({}, "one of the two"), ({"preset" : "safety", **one}, "one of the two"), ({"preset" : "x"}, "no preset"),
			({"modules" : []}, "at least one"), ({"modules" : ["CORE"]}, "can't be switched"), ({**one, "x" : 1}, ""),
			({**one, "answers" : {"SAFETY" : {"raid" : True}}}, "isn't being set up"), ({**one, "timezone" : "Nowhere"}, "time zone"),
			({**one, "answers" : {"LOGGING" : {"x" : ["1"]}}}, "doesn't ask x"), ({**one, "answers" : {"LOGGING" : {"channel" : True}}}, "a list"),
			({**one, "answers" : {"LOGGING" : {"channel" : ["1", "2"]}}}, "at most 1"),
			({**one, "answers" : {"LOGGING" : {"channel" : ["abc"]}}}, "send IDs"),
			({**one, "answers" : {"LOGGING" : {"channel" : [2 ** 70]}}}, "send IDs"),
			({"modules" : ["AUTOMOD"], "answers" : {"AUTOMOD" : {"rules" : ["words"]}}}, "there is no words"),
			({"modules" : ["SAFETY"], "answers" : {"SAFETY" : {"raid" : ["1"]}}}, "true or false")) :
			with self.subTest(body) :
				self.refused("POST", PATH, body, says=says)
		self.assertEqual(self.on(), set())

	def test_one_refused_answer_doesnt_stop_the_others(self) :
		second = channel(self.guild, discord.TextChannel, 260)
		second.permissions_for = lambda who : discord.Permissions.none() if who.id == BOT else discord.Permissions.all()
		answer = self.ok("POST", PATH, {"modules" : ["LOGGING", "MODERATION"], "answers" : {
			"LOGGING" : {"channel" : ["260"]}, "MODERATION" : {"log" : [str(TEXT)]}}})
		self.assertEqual([(r["module"], r["question"]) for r in answer["refused"]], [("LOGGING", "channel")])
		self.assertIn("#channel260", answer["refused"][0]["reason"])
		self.assertEqual(LogRouter.channel_id(GUILD, ConfigMapping.AUTOMOD_LOG), TEXT)


class TestKinds(unittest.TestCase) :

	def test_each_kind_has_a_picker(self) :
		kinds = {question.kind for step in STEPS.values() for question in step.questions}
		self.assertLessEqual(kinds, {steps.ROLE, CHOICE, SWITCH, *steps.CHANNEL_KINDS})


if __name__ == "__main__" :
	unittest.main()
