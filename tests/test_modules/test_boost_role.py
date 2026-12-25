"""Tests for boosters' own roles (classes/boosts/CustomRoles.py, modules/BoostRole.py, overhaul item 16-4).

Boosters make and change one role within the limits; it sits under the anchor without permissions, other roles keep
their order, and it goes 3 days after the boost ends, also when something on the server changed in between.
"""
import itertools
import random
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.automation.common import Refused
from classes.boosts import CustomRoles, Perks, ReadyRoles, Tracking
from classes.boosts.Perks import GRACE
from classes.gdpr import Registry, Sources  # noqa: F401
from classes.kernel import Scheduler, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions
from modules.BoostRole import BoostRoleCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_boost_perks import BOT_ROLE, GOLD, HIGH, SHINY, STAFF, STAFF_ROLE, PerkCase, http_error
from tests.test_modules.test_boost_tracking import ALEX, GUILD, OLD, SAM
from views.boosts.BoostPanel import BoostPanel, summary

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
LATER = timedelta(minutes=10)


class FakeRole(discord.Role) :
	"""A role whose calls to Discord can be replaced."""


class RoleCase(PerkCase) :
	"""The server from PerkCase, with Shiny as the anchor. create(), move() and delete() play Discord."""

	def setUp(self) :
		super().setUp()
		CustomRoles.reset()
		ReadyRoles.reset()
		self.addCleanup(CustomRoles.reset)
		self.addCleanup(ReadyRoles.reset)
		self.set_handlers([CustomRoles.on_start], [CustomRoles.on_end])
		self.ids = itertools.count(900)
		self.guild.name = "Boosted"
		self.guild.features, self.guild.premium_tier = ["ROLE_ICONS"], 2
		for role_id, name, position in ((GUILD, "@everyone", 0), (GOLD, "Gold", 1), (SHINY, "Shiny", 2),
		                                (STAFF_ROLE, "Staff", 3), (BOT_ROLE, "Bot", 4), (HIGH, "High", 5)) :
			self.roles[role_id] = self.make_role(role_id, name, position)
		self.guild.me.top_role = self.roles[BOT_ROLE]
		type(self.guild).roles = property(lambda guild : sorted(self.roles.values()))
		self.guild.create_role = AsyncMock(side_effect=self.create)
		self.guild.fetch_roles = AsyncMock(side_effect=lambda : random.sample(list(self.roles.values()), len(self.roles)))
		self.guild.edit_role_positions = AsyncMock(side_effect=self.move)
		self.roles[STAFF_ROLE]._permissions = discord.Permissions(moderate_members=True).value
		self.log = patch.object(CustomRoles.LogRouter, "post", MagicMock()).start()
		self.addCleanup(patch.stopall)
		ConfigData().add_key(GUILD, ConfigMapping.BOOST_ROLE_ANCHOR, SHINY, overwrite=True)
		ConfigData().add_key(GUILD, ConfigMapping.BOOST_OWN_ROLES, "ENABLED", overwrite=True)
		self.commands = BoostRoleCommands(self.bot)
		self.sam = self.member(SAM, OLD)

	def make_role(self, role_id, name, position, permissions=0, colour=0) :
		role = FakeRole(guild=self.guild, state=MagicMock(), data={
			"id" : role_id, "name" : name, "position" : position, "permissions" : str(permissions),
			"colors" : {"primary_color" : colour}})
		role.delete, role.edit = AsyncMock(side_effect=lambda **_ : self.delete(role)), AsyncMock()
		return role

	def create(self, **options) :
		self.created = options
		role = self.make_role(next(self.ids), options["name"], 1, options["permissions"].value, options["colour"])
		for other in self.roles.values() :
			if other.position >= 1 :
				other.position += 1
		self.roles[role.id] = role
		return role

	def move(self, positions, reason) :
		if any(role >= self.roles[BOT_ROLE] for role in positions) :
			raise http_error(403)
		for role, position in positions.items() :
			self.roles[role.id].position = position

	def delete(self, role) :
		del self.roles[role.id]
		for member in self.members.values() :
			member.roles = [r for r in member.roles if r.id != role.id]

	def order(self) -> list[str] :
		return [role.name for role in self.guild.roles[1:]]

	async def save(self, member=None, **options) -> str :
		return await CustomRoles.save(member or self.sam, **options)

	async def refuses(self, text: str, **options) -> None :
		with self.assertRaises(Refused) as refused :
			await self.save(**options)
		self.assertIn(text, str(refused.exception))

	def wait(self, time: timedelta = LATER) -> None :
		"""Lets the 10 minutes between two changes pass."""
		patch.object(CustomRoles, "_now", return_value=datetime.now(timezone.utc) + time).start()

	@staticmethod
	def row(member_id: int = SAM) :
		return BoosterRoleTransactions().get(GUILD, member_id)

	def role(self, member_id: int = SAM) :
		return self.roles.get(self.row(member_id).role_id)

	def told(self) -> str :
		return "\n".join(call.args[2].text for call in self.log.call_args_list)


class TestMaking(RoleCase) :

	async def test_a_new_role(self) :
		answer = await self.save(name="Sunny ☀️", colour=0xFF8800, icon=PNG)
		self.assertIn(self.role().mention, answer)
		self.assertNotIn("⚠️", answer)
		self.assertEqual((self.created["permissions"].value, self.created["hoist"], self.created["mentionable"]),
		                 (0, False, False))
		self.assertEqual((self.created["name"], self.created["colour"], self.created["display_icon"]),
		                 ("Sunny ☀️", 0xFF8800, PNG))
		self.assertEqual(self.order(), ["Gold", "Sunny ☀️", "Shiny", "Staff", "Bot", "High"])
		self.assertEqual(self.held(), [self.role().id])
		self.assertIn("Sunny", self.told())
		self.assertIn("new icon", self.told())

	async def test_one_role_per_booster(self) :
		await self.save(name="One")
		role = self.role()
		self.wait()
		await self.save(name="Two", colour=0)
		self.guild.create_role.assert_awaited_once()
		changes = role.edit.await_args.kwargs
		self.assertEqual((changes["name"], changes["colour"], changes["permissions"].value, changes["hoist"]), ("Two", 0, 0, False))
		self.assertNotIn("display_icon", changes)
		self.wait(2 * LATER)
		await self.save(no_icon=True)
		self.assertIsNone(role.edit.await_args.kwargs["display_icon"])
		self.assertNotIn("name", role.edit.await_args.kwargs)

	async def test_two_boosters(self) :
		await self.save(name="Sam's")
		await self.save(self.member(ALEX, OLD), name="Alex's")
		self.assertEqual(self.order(), ["Gold", "Sam's", "Alex's", "Shiny", "Staff", "Bot", "High"])
		moved = self.guild.edit_role_positions.await_count
		self.wait()
		await self.save(colour=5)
		self.assertEqual(self.guild.edit_role_positions.await_count, moved, "only other booster roles are in between")

	async def test_who_may(self) :
		self.sam.premium_since = None
		await self.refuses("Only members who boost", name="x")
		self.sam.premium_since = OLD
		ConfigData().remove_key(GUILD, ConfigMapping.BOOST_ROLE_ANCHOR)
		await self.refuses("told the server's staff", name="x")
		self.assertIn("pick the role that these go under", self.told())
		self.guild.create_role.assert_not_awaited()

	async def test_ten_minutes_between_changes(self) :
		await self.save(name="One")
		await self.refuses("once every 10 minutes", name="Two")
		await CustomRoles.remove(self.sam)
		await self.refuses("once every 10 minutes", name="Two")  # deleting it is no way around that
		CustomRoles.reset()  # after a restart
		await self.save(name="Two")
		CustomRoles.reset()
		await self.refuses("once every 10 minutes", name="Three")
		self.wait()
		await self.save(name="Three")

	async def test_a_refusal_doesnt_use_up_the_turn(self) :
		self.guild.create_role.side_effect = http_error(400)
		await self.refuses("another image", name="One", icon=PNG)
		self.guild.create_role.side_effect = self.create
		await self.save(name="One")

	async def test_a_new_role_needs_a_name(self) :
		await self.refuses("Fill in `name`", colour=5)

	async def test_the_server_is_almost_full(self) :
		for number in range(CustomRoles.MAX_SERVER_ROLES - CustomRoles.KEEP_FREE - len(self.roles) - 1) :
			self.roles[5000 + number] = self.make_role(5000 + number, f"r{number}", 1)
		await self.save(name="Last")
		await self.refuses("almost as many roles", member=self.member(ALEX, OLD), name="Too many")
		self.assertIn("Discord allows 250", self.told())
		self.wait()
		await self.save(name="Still changes")

	async def test_a_role_that_cant_be_saved_is_deleted_again(self) :
		with patch.object(BoosterRoleTransactions, "save", side_effect=RuntimeError("down")), self.assertRaises(RuntimeError) :
			await self.save(name="One")
		self.assertNotIn("One", self.order())


class TestNames(RoleCase) :

	def name(self, typed: str) -> str :
		return CustomRoles.clean_name(self.guild, typed)

	async def test_good_names(self) :
		for name in ("Sunny", "🌸", "👨‍👩‍👧", "Модель", "Dog mom", "The Golden one", "Modern") :
			self.assertEqual(self.name(name), name)
		self.assertEqual(self.name("  Su\u200bnny\n  day\u202e "), "Sunny day")

	async def test_bad_names(self) :
		for typed, why in ((" \u200b ", "can see"), ("\u3164", "can see"), ("\u200d", "can see"), ("x" * 51, "50 characters"),
		                   ("Admin", "looks like a staff role"), ("𝓜𝓸𝓭", "looks like a staff role"), ("moderators", "looks like a staff role"),
		                   ("★ A\u200ddmin ★", "looks like a staff role"), ("@everyone", "looks like a staff role"),
		                   ("gold", "already has a role"), ("[Gold]", "already has a role"),
		                   ("Head Staff", "server's staff roles")) :
			with self.subTest(typed), self.assertRaises(Refused) as refused :
				self.name(typed)
			self.assertIn(why, str(refused.exception))

	async def test_the_servers_word_rules(self) :
		with patch.object(CustomRoles.Engine, "word_problem", side_effect=lambda guild_id, text : "No." if "bad" in text else None) :
			await self.refuses("can't use that name. No.", name="bad")
			await self.save(name="good")
		with patch.object(CustomRoles.Engine, "word_problem", return_value="No.") :
			self.wait()
			await self.save(name="good", colour=5)  # it already has that name

	async def test_boosters_can_have_the_same_name(self) :
		await self.save(name="Blue")
		await self.save(self.member(ALEX, OLD), name="Blue")

	async def test_colours(self) :
		for typed, colour in (("#ff8800", 0xFF8800), ("FF8800", 0xFF8800), ("none", 0), ("#000000", 1)) :
			self.assertEqual(CustomRoles.parse_colour(typed), colour)
		for typed in ("orange", "#fff", "#gggggg") :
			with self.assertRaises(Refused) :
				CustomRoles.parse_colour(typed)


class TestIcons(RoleCase) :

	@staticmethod
	def file(data=PNG, size=None) :
		return SimpleNamespace(size=size or len(data), read=AsyncMock(return_value=data))

	async def no(self, text, file) :
		with self.assertRaises(Refused) as refused :
			await CustomRoles.read_icon(self.guild, file)
		self.assertIn(text, str(refused.exception))

	async def test_icons(self) :
		self.assertEqual(await CustomRoles.read_icon(self.guild, self.file()), PNG)
		await CustomRoles.read_icon(self.guild, self.file(b"\xff\xd8\xff123"))
		await self.no("PNG or JPEG", self.file(b"GIF89a123"))
		big = self.file(size=256 * 1024 + 1)
		await self.no("at most 256 KB", big)
		big.read.assert_not_awaited()
		broken = self.file()
		broken.read.side_effect = http_error(404)
		await self.no("couldn't read", broken)

	async def test_boost_level(self) :
		self.guild.features, self.guild.premium_tier = [], 1
		await self.no("needs boost level 2, and it has level 1", self.file())


class TestPlace(RoleCase) :

	def simulate(self, positions: list[int], ours: set[int], anchor: int) -> tuple[list[int], list[int], dict] :
		"""The order of the roles 1..n with these positions, before and after moving `ours` below the anchor."""
		roles = sorted(self.make_role(number, str(number), position) for number, position in enumerate(positions, start=1))
		roles.insert(0, self.roles[GUILD])
		before = [role.id for role in roles]
		changes = CustomRoles.new_positions(roles, ours, anchor)
		for role, position in changes.items() :
			role.position = position
		return before, [role.id for role in sorted(roles)], changes

	async def test_other_roles_keep_their_order(self) :
		dice = random.Random(16)
		for _ in range(400) :
			count = dice.randint(3, 9)
			# Positions with gaps, and several roles on the same one, as Discord can have them.
			positions = [dice.randint(1, 12) for _ in range(count)]
			numbers = list(range(1, count + 1))
			dice.shuffle(numbers)
			anchor, ours = numbers[0], set(numbers[1 :1 + dice.randint(1, 2)])
			before, after, _ = self.simulate(positions, ours, anchor)
			self.assertEqual([i for i in before if i not in ours], [i for i in after if i not in ours])
			place = after.index(anchor)
			self.assertEqual(set(after[place - len(ours) :place]), ours)

	async def test_roles_above_the_anchor_are_left_alone(self) :
		_, _, changes = self.simulate([1, 2, 3, 7, 9], {1}, 3)
		self.assertLessEqual({role.id for role in changes}, {1, 2, 3})
		_, _, changes = self.simulate([1, 2, 3, 4, 5], {2}, 3)
		self.assertEqual(changes, {})

	async def test_dragged_away_by_hand(self) :
		await self.save(name="Sunny")
		self.role().position = 0
		self.wait()
		await self.save(colour=5)
		self.assertEqual(self.order(), ["Gold", "Sunny", "Shiny", "Staff", "Bot", "High"])

	async def test_discord_wont_move_it(self) :
		self.guild.edit_role_positions.side_effect = http_error(403)
		self.assertIn("right place", await self.save(name="Sunny"))
		self.assertEqual(self.held(), [self.role().id])


class TestAnchor(RoleCase) :

	def setUp(self) :
		super().setUp()
		self.staff = self.member(STAFF)
		self.staff.top_role = self.roles[HIGH]

	async def test_picking_another_moves_the_roles(self) :
		await self.save(name="Sunny")
		CustomRoles.set_anchor(self.staff, self.roles[GOLD])
		await self.drain()
		self.assertEqual(self.order(), ["Sunny", "Gold", "Shiny", "Staff", "Bot", "High"])

	async def test_refused(self) :
		self.staff.top_role = self.roles[STAFF_ROLE]
		for role, why in ((GUILD, "Nothing can go below"), (HIGH, "not below your highest role"),
		                  (STAFF_ROLE, "not below your highest role")) :
			with self.assertRaises(Refused) as refused :
				CustomRoles.set_anchor(self.staff, self.roles[role])
			self.assertIn(why, str(refused.exception))
		self.staff.top_role = self.roles[HIGH]
		with self.assertRaises(Refused) :
			CustomRoles.set_anchor(self.staff, self.roles[BOT_ROLE])
		self.assertEqual(CustomRoles.anchor_id(GUILD), SHINY)

	async def test_problems_in_sentences(self) :
		self.assertEqual(CustomRoles.anchor_problems(self.guild), [])
		CustomRoles.set_anchor(self.staff, self.roles[STAFF_ROLE])
		self.assertEqual(CustomRoles.anchor_problems(self.guild), [], "boosters come below the staff role itself")
		self.roles[STAFF_ROLE].position, self.roles[SHINY].position = 2, 3
		CustomRoles.set_anchor(self.staff, self.roles[SHINY])
		self.assertIn("above **Staff**, so Discord won't let", CustomRoles.anchor_problems(self.guild)[0])
		self.assertIn("⚠️ Booster roles are above", summary(self.guild))
		self.roles[SHINY].position = 50
		self.assertIn("**Shiny**, the role that booster roles go under, is not below", CustomRoles.anchor_problems(self.guild)[0])
		self.guild.me.guild_permissions = discord.Permissions.none()
		self.assertIn("Manage Roles", CustomRoles.anchor_problems(self.guild)[0])
		del self.roles[SHINY]
		self.assertIn("was deleted", CustomRoles.anchor_problems(self.guild)[0])
		CustomRoles.set_anchor(self.staff, None)
		self.assertIn("pick the role that these go under", CustomRoles.anchor_problems(self.guild)[0])
		CustomRoles.set_on(self.staff, False)
		self.assertEqual(CustomRoles.anchor_problems(self.guild), [])

	async def test_the_anchor_is_gone(self) :
		await self.save(name="Sunny")
		del self.roles[SHINY]
		self.wait()
		self.log.reset_mock()
		await self.refuses("told the server's staff", colour=5)
		await self.refuses("told the server's staff", colour=5)
		self.log.assert_called_once()
		self.assertIn("was deleted", self.told())
		self.sam.premium_since = None
		CustomRoles.on_end(GUILD, SAM, False)
		await self.after(GRACE + 2 * LATER)
		self.assertNotIn("Sunny", self.order(), "it still goes after the boost")

	async def test_in_the_panel(self) :
		panel = BoostPanel(self.staff)
		self.assertEqual([d.id for d in panel.anchor.default_values], [SHINY])
		self.assertIn(f"just below <@&{SHINY}>", summary(self.guild))
		interaction = SimpleNamespace(user=self.staff, guild=self.guild, followup=SimpleNamespace(send=AsyncMock()),
		                              response=SimpleNamespace(edit_message=AsyncMock()))
		await panel.anchor.callback.callback(panel, interaction, SimpleNamespace(values=[self.roles[HIGH]]))
		self.assertIn("❌", interaction.followup.send.await_args.args[0])
		await panel.anchor.callback.callback(panel, interaction, SimpleNamespace(values=[]))
		self.assertIn("own: not working", interaction.response.edit_message.await_args.kwargs["content"])

	async def test_no_staff_group(self) :
		await self.save(name="Sunny")
		self.staff.id = self.guild.owner_id
		with self.assertRaises(StaffScopes.StaffGroupError) as refused :
			StaffScopes.set_role(self.staff, StaffScopes.MODERATOR, self.role())
		self.assertIn("boosts the server", str(refused.exception))


class TestSwitch(RoleCase) :
	"""Boosters' own roles are an option next to the ready-made roles. Gold is on the list here, and not a perk."""

	def setUp(self) :
		super().setUp()
		self.staff = self.member(STAFF)
		self.staff.top_role = self.roles[HIGH]
		ConfigData().set_id_list(GUILD, ConfigMapping.BOOST_PERK_ROLES, set())
		ConfigData().set_id_list(GUILD, ConfigMapping.BOOST_READY_ROLES, {GOLD})

	async def test_off_by_default_also_with_an_anchor(self) :
		ConfigData().remove_key(GUILD, ConfigMapping.BOOST_OWN_ROLES)
		self.assertFalse(CustomRoles.is_on(GUILD))
		await self.refuses("uses ready-made roles for boosters. Pick one with `/boostrole choose`", name="x")
		self.sam.premium_since = None
		await self.refuses("uses ready-made roles", name="x")  # they shouldn't boost for this
		ConfigData().set_id_list(GUILD, ConfigMapping.BOOST_READY_ROLES, set())
		await self.refuses("doesn't offer", name="x")
		self.guild.create_role.assert_not_awaited()
		self.assertIn("own: off", summary(self.guild))

	async def test_switching_it_off_later(self) :
		await self.save(name="Sunny")
		role = self.role()
		CustomRoles.set_on(self.staff, False)
		self.wait()
		await self.refuses("Yours stays until your boost ends", name="Moony")
		role.edit.assert_not_awaited()
		self.assertEqual(self.held(), [role.id])
		self.assertIn("Existing ones (1) can't be changed, and stay until", summary(self.guild))
		self.assertIn("deleted", await CustomRoles.remove(self.sam))
		self.assertNotIn("Sunny", self.order())
		self.assertIn("Gold", self.order())
		self.assertNotIn("Existing ones", summary(self.guild))

	async def test_switched_off_it_still_goes_after_the_boost(self) :
		self.sam.premium_since = None
		await self.start()
		await self.save(name="Sunny")
		CustomRoles.set_on(self.staff, False)
		await self.end()
		await self.start()
		await self.after(GRACE)
		self.assertIn("Sunny", self.order(), "boosting again keeps it")
		await self.end()
		await self.after(GRACE)
		self.assertNotIn("Sunny", self.order())

	async def test_the_button(self) :
		interaction = SimpleNamespace(user=self.staff, guild=self.guild, response=SimpleNamespace(edit_message=AsyncMock()))
		for on, label in ((False, "Allow boosters' own roles"), (True, "Stop boosters' own roles")) :
			panel = BoostPanel(self.staff)
			with patch.object(CustomRoles, "log_change_by") as logged :
				await panel.own.callback.callback(panel, interaction, panel.own)
			logged.assert_called_once()
			self.assertEqual(CustomRoles.is_on(GUILD), on)
			self.assertEqual(interaction.response.edit_message.await_args.kwargs["view"].own.label, label)

	async def test_their_own_role_replaces_the_one_from_the_list(self) :
		await ReadyRoles.choose(self.sam, GOLD)
		self.assertEqual(self.held(), [GOLD])
		answer = await self.save(name="Sunny")
		self.assertIn(f"It replaces <@&{GOLD}>", answer)
		self.assertNotIn("⚠️", answer)
		self.assertEqual(self.held(), [self.role().id])

	async def test_never_both_when_the_old_one_is_stuck(self) :
		await ReadyRoles.choose(self.sam, GOLD)
		self.sam.remove_roles.side_effect = http_error(403)
		self.assertIn("can't have both", await self.save(name="Sunny"))
		self.assertEqual(self.held(), [GOLD])
		self.sam.remove_roles.side_effect = lambda role, reason : self.sam.roles.remove(role)
		self.wait()
		await self.save(colour=5)
		self.assertEqual(self.held(), [self.role().id], "the next change puts it right")

	async def test_discord_is_down_when_it_is_given(self) :
		self.guild.fetch_member.side_effect = http_error(503)
		self.assertIn("couldn't give you the role", await self.save(name="Sunny"))
		self.assertEqual(self.held(), [])

	async def test_with_their_own_role_they_cant_pick(self) :
		await self.save(name="Sunny")
		with self.assertRaisesRegex(Refused, "/boostrole remove") :
			await ReadyRoles.choose(self.sam, GOLD)
		self.assertEqual(self.held(), [self.role().id])
		await CustomRoles.remove(self.sam)
		await ReadyRoles.choose(self.sam, GOLD)
		self.assertEqual(self.held(), [GOLD])

	async def test_a_boosters_role_cant_be_on_a_list(self) :
		await self.save(name="Sunny")
		for change in (ReadyRoles.set_roles, Perks.set_roles) :
			with self.assertRaisesRegex(Refused, "belongs to a member") :
				change(self.staff, [self.role()])


class TestEnding(RoleCase) :

	def setUp(self) :
		super().setUp()
		self.sam.premium_since = None

	async def make(self) -> None :
		await self.start()
		await self.save(name="Sunny")

	async def test_three_days_after_the_boost(self) :
		await self.make()
		await self.end()
		await self.after(GRACE - timedelta(minutes=1))
		self.assertIn("Sunny", self.order())
		Scheduler._handlers.clear()  # a restart
		Scheduler._queued.clear()
		BoostRoleCommands(self.bot)
		await self.after(GRACE)
		self.assertNotIn("Sunny", self.order())
		self.assertIsNone(self.row())
		self.assertEqual(Scheduler.pending(GUILD), [])

	async def test_boosting_again_cancels_it(self) :
		await self.make()
		await self.end()
		await self.start()
		self.assertEqual(Scheduler.pending(GUILD), [])
		await self.after(GRACE)
		self.assertIn("Sunny", self.order())

	async def test_the_member_left(self) :
		await self.make()
		await self.leave()
		await self.after(GRACE)
		self.assertNotIn("Sunny", self.order())
		self.assertIsNone(self.row())

	async def test_left_and_back_in_time(self) :
		await self.make()
		await self.leave()
		self.member(SAM)  # without roles
		await self.start()
		self.assertEqual(self.held(), [self.role().id])

	async def test_with_the_module_off(self) :
		await self.make()
		self.switch(False)
		await self.end()
		await self.after(GRACE)
		self.assertNotIn("Sunny", self.order())

	async def test_a_boost_that_discord_says_is_still_going(self) :
		await self.make()
		CustomRoles.on_end(GUILD, SAM, False)
		await self.after(GRACE)
		self.assertIn("Sunny", self.order())
		self.assertIsNotNone(self.row())

	async def test_deleted_by_hand(self) :
		await self.make()
		await self.end()
		role = self.role()
		self.delete(role)
		await self.commands.on_guild_role_delete(role)
		self.assertEqual((self.row(), Scheduler.pending(GUILD)), (None, []))
		await self.start()
		self.wait()
		await self.save(name="Again")
		self.assertIn("Again", self.order())

	async def test_deleted_by_hand_while_the_bot_was_offline(self) :
		await self.make()
		self.delete(self.role())
		self.wait()
		await self.save(name="Again")
		self.assertEqual(self.role().name, "Again")
		self.delete(self.role())
		await self.end()
		await self.after(GRACE + LATER)
		self.assertIsNone(self.row())

	async def test_the_bot_cant_delete_it(self) :
		await self.make()
		await self.end()
		role = self.role()
		role.position = 50
		self.log.reset_mock()
		await self.after(GRACE)
		self.assertIn("couldn't delete", self.told())
		self.log.assert_called_once()
		action, = Scheduler.pending(GUILD, CustomRoles.KIND)
		self.assertEqual(action.details["tries"], 1)
		role.position = 1
		await self.after(GRACE + timedelta(hours=1))
		self.assertNotIn("Sunny", self.order())

	async def test_discord_is_down(self) :
		await self.make()
		await self.end()
		self.guild.fetch_member.side_effect = http_error(500)
		await self.after(GRACE)
		self.assertEqual(len(Scheduler.pending(GUILD, CustomRoles.KIND, SAM)), 1)
		self.guild.unavailable = True
		await self.after(GRACE + timedelta(hours=1))
		self.guild.unavailable, self.guild.fetch_member.side_effect = False, self.fetch
		await self.after(GRACE + timedelta(hours=2))
		self.assertIsNone(self.row())

	async def test_removing_it(self) :
		await self.make()
		await self.end()  # also after the boost
		self.assertIn("deleted", await CustomRoles.remove(self.sam))
		self.assertEqual((self.row(), Scheduler.pending(GUILD)), (None, []))
		with self.assertRaises(Refused) :
			await CustomRoles.remove(self.sam)

	async def test_gdpr_removal(self) :
		for ending in (False, True) :
			CustomRoles.reset()
			await self.make()
			if ending :
				await self.end()
			self.assertEqual(Registry.erase(SAM), [])
			self.assertIsNone(self.row())
			await self.after(timedelta(minutes=1))
			self.assertNotIn("Sunny", self.order(), "also while they boost")
			self.assertEqual(Scheduler.pending(GUILD), [])


class TestCommands(RoleCase) :

	def interaction(self) :
		interaction = SimpleNamespace(user=self.sam, guild=self.guild, followup=SimpleNamespace(send=AsyncMock()))
		interaction.response = SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(),
		                                       is_done=lambda : interaction.response.defer.await_count > 0)
		return interaction

	async def run_set(self, **options) -> str :
		interaction = self.interaction()
		await self.commands.set_.callback(self.commands, interaction, **options)
		await self.drain()
		call = (interaction.followup.send if interaction.response.is_done() else interaction.response.send_message).await_args
		self.assertTrue(call.kwargs["ephemeral"])
		return call.args[0]

	async def test_set(self) :
		self.assertIn("ready", await self.run_set(name="Sunny", colour="#ff8800", icon=TestIcons.file()))
		self.assertEqual(self.created["colour"], 0xFF8800)
		self.assertIn("10 minutes", await self.run_set(name="Sunny"))

	async def test_refused_before_anything_happens(self) :
		self.assertIn("Fill in", await self.run_set())
		self.assertIn("not both", await self.run_set(icon=TestIcons.file(), remove_icon=True))
		self.assertIn("Type the colour", await self.run_set(name="x", colour="orange"))
		self.assertIn("PNG or JPEG", await self.run_set(name="x", icon=TestIcons.file(b"nope")))
		self.guild.create_role.assert_not_awaited()

	async def test_twice_at_once_makes_one_role(self) :
		first, second = self.interaction(), self.interaction()
		await self.commands.set_.callback(self.commands, first, name="One")
		await self.commands.set_.callback(self.commands, second, name="Two")
		await self.drain()
		self.guild.create_role.assert_awaited_once()
		self.assertIn("10 minutes", second.followup.send.await_args.args[0])

	async def test_a_boost_the_bot_hadnt_seen_yet_still_ends(self) :
		await self.run_set(name="Sunny")
		self.sam.premium_since = None
		await Tracking.compare(self.guild)
		await self.after(GRACE)
		self.assertNotIn("Sunny", self.order())

	async def test_remove(self) :
		await self.run_set(name="Sunny")
		interaction = self.interaction()
		await self.commands.remove.callback(self.commands, interaction)
		await self.drain()
		self.assertIn("deleted", interaction.followup.send.await_args.args[0])

	async def test_something_breaks(self) :
		interaction = self.interaction()
		with patch.object(CustomRoles, "remove", side_effect=RuntimeError("no")) :
			await self.commands.remove.callback(self.commands, interaction)
			with self.assertLogs(level="ERROR") :
				await self.drain()
		self.assertIn("went wrong", interaction.followup.send.await_args.args[0])


if __name__ == "__main__" :
	unittest.main()
