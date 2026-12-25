"""Tests for the ready-made roles that boosters pick from (classes/boosts/ReadyRoles.py, views/boosts/ReadyRoleMenu.py).

A booster has at most one role from the list. Nobody gets a role that makes them staff, it goes 3 days after the boost, and
what is also a perk is left alone. How this goes together with a role of their own is in test_boost_role.
"""
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from classes.automation.common import Refused
from classes.boosts import Perks, ReadyRoles, Tracking
from classes.boosts.Perks import GRACE, KIND
from classes.kernel import Scheduler
from classes.kernel.ConfigData import ConfigData
from modules.BoostRole import BoostRoleCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_boost_perks import BOT_ROLE, GOLD, HIGH, SHINY, STAFF, STAFF_ROLE, PerkCase, http_error
from tests.test_modules.test_boost_tracking import ALEX, GUILD, OLD, SAM
from views.boosts.BoostPanel import BoostPanel, summary
from views.boosts.ReadyRoleMenu import ReadyRoleMenu

BAN = discord.Permissions(ban_members=True).value


class ReadyCase(PerkCase) :
	"""The server from PerkCase without perks. Gold and Shiny are on the list, and Sam boosts."""

	def setUp(self) :
		super().setUp()
		ReadyRoles.reset()
		self.addCleanup(ReadyRoles.reset)
		self.store(ConfigMapping.BOOST_PERK_ROLES)
		self.store(ConfigMapping.BOOST_READY_ROLES, GOLD, SHINY)
		self.staff = self.member(STAFF)
		self.staff.top_role = self.roles[BOT_ROLE]
		self.sam = self.member(SAM, OLD)
		self.commands = BoostRoleCommands(self.bot)

	@staticmethod
	def store(key, *roles: int) -> None :
		ConfigData().set_id_list(GUILD, key, set(roles))

	def listed(self) -> list[int] :
		return [role.id for role in ReadyRoles.roles(self.guild)]

	async def pick(self, role_id: int, member=None) -> str :
		return await ReadyRoles.choose(member or self.sam, role_id)

	async def refuses(self, text: str, role_id: int = GOLD) -> None :
		with self.assertRaises(Refused) as refused :
			await self.pick(role_id)
		self.assertIn(text, str(refused.exception))


class TestPicking(ReadyCase) :

	async def test_pick_swap_and_drop(self) :
		self.assertEqual(await self.pick(GOLD), f"You now have <@&{GOLD}>.")
		self.assertEqual(await self.pick(SHINY), f"You now have <@&{SHINY}> instead of <@&{GOLD}>.")
		self.assertEqual(self.held(), [SHINY])
		self.assertIn("already have", await self.pick(SHINY))
		self.assertIn("no longer have", await ReadyRoles.give_back(self.sam))
		self.assertEqual(self.held(), [])
		with self.assertRaisesRegex(Refused, "don't have a booster role") :
			await ReadyRoles.give_back(self.sam)

	async def test_other_roles_stay(self) :
		self.sam.roles.append(self.roles[STAFF_ROLE])
		await self.pick(GOLD)
		await self.pick(SHINY)
		self.assertEqual(self.held(), [STAFF_ROLE, SHINY])

	async def test_only_one_even_if_the_bots_own_list_is_late(self) :
		await self.pick(GOLD)
		late = SimpleNamespace(id=SAM, guild=self.guild, roles=[], premium_since=OLD)
		await self.pick(SHINY, late)
		self.assertEqual(self.held(), [SHINY])

	async def test_not_boosting(self) :
		self.sam.premium_since = None
		await self.refuses("Only members who boost")
		self.sam.add_roles.assert_not_awaited()

	async def test_not_on_the_list(self) :
		await self.pick(GOLD)
		for role_id in (STAFF_ROLE, 999) :
			await self.refuses("isn't on the list any more", role_id)
		self.assertEqual(self.held(), [GOLD])

	async def test_no_list_or_no_module(self) :
		self.store(ConfigMapping.BOOST_READY_ROLES)
		await self.refuses("no ready-made roles")
		self.store(ConfigMapping.BOOST_READY_ROLES, GOLD)
		self.switch(False)
		await self.refuses("Boosts")
		self.assertEqual(self.held(), [])

	async def test_a_role_that_became_dangerous(self) :
		await self.pick(SHINY)
		self.roles[GOLD]._permissions = BAN
		await self.refuses("can't be given right now")
		await self.refuses("can't be given right now")
		self.assertEqual(self.held(), [SHINY], "they keep what they had")
		self.assertEqual(self.logged().count("too powerful"), 1)
		self.assertEqual([role.id for role in ReadyRoles.options(self.guild)], [SHINY])
		self.assertIn("⚠️ **Gold**", summary(self.guild))

	async def test_a_role_above_the_bot(self) :
		self.roles[GOLD].position = 50
		await self.refuses("can't be given right now")
		self.assertIn("not below", self.logged())

	async def test_discord_refuses_to_give(self) :
		await self.pick(GOLD)
		self.sam.add_roles.side_effect = http_error(403)
		await self.refuses(f"no longer have <@&{GOLD}>", SHINY)
		self.assertIn("didn't let me give **Shiny**", self.logged())

	async def test_the_old_role_is_stuck(self) :
		await self.pick(GOLD)
		self.roles[GOLD].position = 50
		await self.refuses("couldn't take", SHINY)
		self.assertEqual(self.held(), [GOLD], "never two")

	async def test_the_member_left(self) :
		del self.members[SAM]
		await self.refuses("no longer in this server")


class TestAfterTheBoost(ReadyCase) :

	def setUp(self) :
		super().setUp()
		self.sam.premium_since = None

	async def make(self) -> None :
		await self.start()
		await self.pick(GOLD)

	async def test_three_days_after(self) :
		await self.make()
		await self.end()
		await self.after(GRACE - timedelta(minutes=1))
		self.assertEqual(self.held(), [GOLD])
		await self.refuses("Only members who boost", SHINY)
		await self.after(GRACE)
		self.assertEqual((self.held(), Scheduler.pending(GUILD)), ([], []))

	async def test_boosting_again_in_time(self) :
		await self.make()
		await self.end()
		self.assertEqual(len(Scheduler.pending(GUILD, KIND, SAM)), 1)
		await self.start()
		await self.after(GRACE)
		self.assertEqual((self.held(), Scheduler.pending(GUILD)), ([GOLD], []))

	async def test_with_a_perk(self) :
		self.store(ConfigMapping.BOOST_PERK_ROLES, STAFF_ROLE)
		await self.make()
		self.assertEqual(self.held(), [STAFF_ROLE, GOLD])
		await self.end()
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_the_list_changed_during_the_grace_period(self) :
		await self.make()
		await self.end()
		ReadyRoles.set_roles(self.staff, [self.roles[SHINY]])
		await self.after(GRACE)
		self.assertEqual(self.held(), [], "it takes what was on the list when the boost ended")

	async def test_the_module_was_switched_off(self) :
		await self.make()
		self.switch(False)
		await self.end()
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_giving_it_back_during_the_grace_period(self) :
		await self.make()
		await self.end()
		await ReadyRoles.give_back(self.sam)
		await self.after(GRACE)
		self.assertEqual(self.held(), [])


class TestList(ReadyCase) :

	def choose(self, *roles: int, by=None) -> None :
		ReadyRoles.set_roles(by or self.staff, [self.roles[role] for role in roles])

	async def test_taking_a_role_off_the_list(self) :
		self.member(ALEX, OLD, SHINY)
		await self.pick(GOLD)
		self.choose(SHINY)
		await self.drain()
		self.assertEqual((self.listed(), self.held(SAM), self.held(ALEX)), ([SHINY], [], [SHINY]))

	async def test_nobody_gets_a_role_that_is_added(self) :
		self.choose(GOLD)
		self.choose(GOLD, SHINY)
		await self.drain()
		self.assertEqual(self.held(), [])

	async def test_refused_roles(self) :
		self.roles[STAFF_ROLE]._permissions = BAN
		for role, why in ((STAFF_ROLE, "too powerful"), (HIGH, "not below Forum Manager's")) :
			with self.assertRaisesRegex(Refused, why) :
				self.choose(GOLD, role)
		self.staff.top_role = self.roles[SHINY]
		with self.assertRaisesRegex(Refused, "highest role") :
			self.choose(GOLD)
		with patch("classes.permissions.Roles.StaffModeSettings.reserved", return_value="it's for staff mode"), \
				self.assertRaisesRegex(Refused, "staff mode") :
			self.store(ConfigMapping.BOOST_READY_ROLES)
			self.choose(GOLD)

	async def test_at_most_25(self) :
		with self.assertRaisesRegex(Refused, "at most 25") :
			ReadyRoles.set_roles(self.staff, [self.roles[GOLD]] * 26)

	async def test_a_deleted_role(self) :
		await self.cog.on_guild_role_delete(self.roles.pop(GOLD))
		self.assertEqual(ConfigData().get_id_list(GUILD, ConfigMapping.BOOST_READY_ROLES), {SHINY})
		await self.refuses("isn't on the list")
		del self.roles[SHINY]  # while the bot was offline
		self.assertEqual(self.listed(), [])
		await self.refuses("no ready-made roles", SHINY)


class TestPerksToo(ReadyCase) :
	"""A role is on one list. If the settings ever say otherwise, a perk is never taken from someone who boosts."""

	async def test_not_on_both_lists(self) :
		with self.assertRaisesRegex(Refused, "one of the roles that boosters can pick") :
			Perks.set_roles(self.staff, [self.roles[GOLD]])
		Perks.set_roles(self.staff, [self.roles[STAFF_ROLE]])
		with self.assertRaisesRegex(Refused, "an extra role that every booster gets") :
			ReadyRoles.set_roles(self.staff, [self.roles[GOLD], self.roles[STAFF_ROLE]])
		self.assertEqual(self.listed(), [SHINY, GOLD])

	async def test_a_perk_is_never_swapped(self) :
		self.store(ConfigMapping.BOOST_PERK_ROLES, GOLD)
		self.sam.roles.append(self.roles[GOLD])
		await self.pick(SHINY)
		self.assertEqual(self.held(), [GOLD, SHINY])
		await ReadyRoles.give_back(self.sam)
		self.assertEqual(self.held(), [GOLD])

	async def test_a_role_that_moves_to_the_perks(self) :
		"""Its removal still waits in the queue when it becomes a perk."""
		await self.pick(GOLD)
		ReadyRoles.set_roles(self.staff, [self.roles[SHINY]])
		Perks.set_roles(self.staff, [self.roles[GOLD]])
		await self.drain()
		self.assertEqual(self.held(), [GOLD])


class TestCommand(ReadyCase) :

	def interaction(self) :
		interaction = SimpleNamespace(user=self.sam, guild=self.guild, followup=SimpleNamespace(send=AsyncMock()),
		                              edit_original_response=AsyncMock())
		interaction.response = SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), defer=AsyncMock(),
		                                       is_done=lambda : interaction.response.defer.await_count > 0)
		return interaction

	async def open(self) :
		interaction = self.interaction()
		await self.commands.choose.callback(self.commands, interaction)
		call = interaction.response.send_message.await_args
		self.assertTrue(call.kwargs["ephemeral"])
		return call

	async def test_the_menu(self) :
		call = await self.open()
		self.assertIn("none yet", call.args[0])
		menu = call.kwargs["view"]
		self.assertEqual([(o.label, o.value) for o in menu.role.options], [("Shiny", str(SHINY)), ("Gold", str(GOLD))])
		interaction = self.interaction()
		await menu.role.callback.callback(menu, interaction, SimpleNamespace(values=[str(GOLD)]))
		self.assertIsNone(interaction.response.edit_message.await_args.kwargs["view"], "nobody clicks on while it waits")
		await self.drain()
		self.assertEqual(self.held(), [GOLD])
		shown = interaction.edit_original_response.await_args.kwargs
		self.assertIn(f"now have <@&{GOLD}>", shown["content"])
		await shown["view"].none.callback.callback(shown["view"], interaction, None)
		await self.drain()
		self.assertEqual(self.held(), [])

	async def test_refused(self) :
		interaction, menu = self.interaction(), ReadyRoleMenu(ReadyRoles.options(self.guild))
		del self.roles[GOLD]
		await menu.role.callback.callback(menu, interaction, SimpleNamespace(values=[str(GOLD)]))
		await self.drain()
		self.assertIn("❌ That role isn't on the list", interaction.edit_original_response.await_args.kwargs["content"])
		self.sam.premium_since = None
		self.assertIn("Only members who boost", (await self.open()).args[0])

	async def test_no_role_can_be_given(self) :
		self.guild.me.guild_permissions = discord.Permissions.none()
		self.assertIn("None of the roles", (await self.open()).args[0])
		self.assertIn("Manage Roles", self.logged())

	async def test_something_breaks(self) :
		interaction, menu = self.interaction(), ReadyRoleMenu(ReadyRoles.options(self.guild))
		self.guild.fetch_member.side_effect = http_error(503)
		await menu.role.callback.callback(menu, interaction, SimpleNamespace(values=[str(GOLD)]))
		with self.assertLogs(level="ERROR") :
			await self.drain()
		self.assertIn("went wrong", interaction.edit_original_response.await_args.kwargs["content"])

	async def test_a_boost_the_bot_hadnt_seen_yet_still_ends(self) :
		await self.open()
		await self.pick(GOLD)
		self.sam.premium_since = None
		await Tracking.compare(self.guild)
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_remove(self) :
		await self.pick(GOLD)
		interaction = self.interaction()
		await self.commands.remove.callback(self.commands, interaction)
		await self.drain()
		self.assertIn("no longer have", interaction.followup.send.await_args.args[0])
		self.assertEqual(self.held(), [])


class TestPanel(ReadyCase) :

	async def test_picking_the_list(self) :
		panel = BoostPanel(self.staff)
		self.assertEqual({d.id for d in panel.ready.default_values}, {GOLD, SHINY})
		interaction = SimpleNamespace(user=self.staff, guild=self.guild, followup=SimpleNamespace(send=AsyncMock()),
		                              response=SimpleNamespace(edit_message=AsyncMock()))
		await panel.ready.callback.callback(panel, interaction, SimpleNamespace(values=[self.roles[HIGH]]))
		self.assertIn("not below", interaction.followup.send.await_args.args[0])
		await panel.ready.callback.callback(panel, interaction, SimpleNamespace(values=[self.roles[GOLD]]))
		self.assertIn(f"`/boostrole choose`: <@&{GOLD}>\n", interaction.response.edit_message.await_args.kwargs["content"])

	async def test_full_lists_fit_in_a_message(self) :
		some = []
		for number in range(50) :
			role = discord.Role(guild=self.guild, state=self.roles[GOLD]._state, data={
				"id" : 10 ** 18 + number, "name" : f"r{number}", "position" : 1, "permissions" : "0", "colors" : {"primary_color" : 0}})
			self.roles[role.id] = role
			some.append(role.id)
		self.store(ConfigMapping.BOOST_PERK_ROLES, *some[:25])
		self.store(ConfigMapping.BOOST_READY_ROLES, *some[25:])
		text = summary(self.guild)
		self.assertIn("and 15 more", text)
		self.assertTrue(text.endswith("stops for others."))


if __name__ == "__main__" :
	unittest.main()
