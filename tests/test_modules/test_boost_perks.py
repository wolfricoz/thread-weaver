"""Tests for booster perks (classes/boosts/Perks.py, modules/Boosts.py, overhaul item 16-2).

Extra roles arrive when a boost starts and go 3 days after it ends, unless the member boosts again; that survives a
restart, and running early harms nobody. Roles that make someone staff are refused.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.boosts import Perks, Tracking
from classes.boosts.Perks import GRACE, KIND
from classes.automation.common import Refused
from classes.gdpr import Registry, Sources  # noqa: F401
from classes.kernel import Modules, Scheduler, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from database.transactions.ScheduledActionTransactions import ScheduledActionTransactions
from modules.Boosts import BoostCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_boost_tracking import ALEX, GUILD, NOW, OLD, SAM, BoostCase
from views.boosts.BoostPanel import BoostPanel, summary

STAFF, OWNER = 51, 52
GOLD, SHINY, STAFF_ROLE, HIGH, BOT_ROLE = 61, 62, 63, 64, 65


def http_error(status: int, kind=None) :
	kind = kind or {403 : discord.Forbidden, 404 : discord.NotFound}.get(status, discord.HTTPException)
	return kind(SimpleNamespace(status=status, reason=""), "no")


class PerkCase(BoostCase) :
	"""The server from BoostCase, with roles. Gold is a perk; High is above the bot."""

	def setUp(self) :
		super().setUp()
		self.set_handlers([Perks.on_start], [Perks.on_end])
		Queue().clear()
		self.addCleanup(Queue().clear)
		self.guild.owner_id = OWNER
		self.guild.channels = []
		self.roles = {}
		for position, (role_id, name) in enumerate(((GOLD, "Gold"), (SHINY, "Shiny"), (STAFF_ROLE, "Staff"),
		                                            (BOT_ROLE, "Bot"), (HIGH, "High")), start=1) :
			self.roles[role_id] = discord.Role(guild=self.guild, state=MagicMock(), data={
				"id" : role_id, "name" : name, "position" : position, "permissions" : "0", "colors" : {"primary_color" : 0}})
		self.guild.get_role = self.roles.get
		self.guild.me = SimpleNamespace(id=1, top_role=self.roles[BOT_ROLE],
		                                guild_permissions=discord.Permissions(manage_roles=True))
		self.guild.premium_subscriber_role = None
		type(self.guild).premium_subscribers = property(lambda guild : [m for m in self.members.values() if m.premium_since])
		self.guild.fetch_member = AsyncMock(side_effect=self.fetch)
		ConfigData().set_id_list(GUILD, ConfigMapping.BOOST_PERK_ROLES, {GOLD})
		for target, name in ((Perks.LogRouter, "post"), (Perks.PermissionNotice, "notify")) :
			patcher = patch.object(target, name, AsyncMock() if name == "notify" else MagicMock())
			setattr(self, name, patcher.start())
			self.addCleanup(patcher.stop)
		handlers = patch.dict(Scheduler._handlers)
		handlers.start()
		self.addCleanup(handlers.stop)
		self.cog = BoostCommands(self.bot)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)

	def fetch(self, member_id: int) :
		if member_id not in self.members :
			raise http_error(404)
		return self.members[member_id]

	def member(self, member_id: int = SAM, since: datetime | None = None, *roles: int) :
		member = super().member(member_id, since)
		member.roles = [self.roles[role] for role in roles]
		member.mention = f"<@{member_id}>"
		member.guild_permissions = discord.Permissions(manage_roles=True)
		member.top_role = self.roles[STAFF_ROLE]
		member.get_role = lambda i : next((role for role in member.roles if role.id == i), None)

		async def add(role, reason) :
			member.roles.append(role)

		async def remove(role, reason) :
			member.roles.remove(role)

		member.add_roles, member.remove_roles = AsyncMock(side_effect=add), AsyncMock(side_effect=remove)
		return member

	def held(self, member_id: int = SAM) -> list[int] :
		return [role.id for role in self.members[member_id].roles]

	async def drain(self) -> None :
		while not Queue().empty() :
			await Queue().start()

	async def after(self, time: timedelta) -> None :
		"""Lets the timed actions run that are due by then."""
		Scheduler.run_due(datetime.now(timezone.utc) + time)
		await self.drain()

	async def end(self, member_id: int = SAM) -> None :
		await self.boost(member_id, since=None)
		await self.drain()

	async def start(self, member_id: int = SAM) -> None :
		await self.boost(member_id)
		await self.drain()

	def logged(self) -> str :
		return "\n".join(call.args[2].text for call in self.post.call_args_list)


class TestGivingAndTaking(PerkCase) :

	async def test_from_boost_to_three_days_after(self) :
		await self.start()
		self.assertEqual(self.held(), [GOLD])
		await self.end()
		await self.after(GRACE - timedelta(minutes=1))
		self.assertEqual(self.held(), [GOLD], "not before the 3 days are over")
		await self.after(GRACE)
		self.assertEqual(self.held(), [])
		self.assertEqual(Scheduler.pending(GUILD), [])

	async def test_boosting_again_in_time_cancels_it(self) :
		await self.start()
		await self.end()
		await self.start()
		self.assertEqual(Scheduler.pending(GUILD), [])
		await self.after(GRACE)
		self.assertEqual(self.held(), [GOLD])
		self.members[SAM].add_roles.assert_awaited_once()

	async def test_it_survives_a_restart(self) :
		await self.start()
		await self.end()
		# All that a restart leaves is the database.
		Scheduler._handlers.clear()
		Scheduler._queued.clear()
		ConfigData().data.clear()
		BoostCommands(self.bot)
		action, = Scheduler.pending(GUILD, KIND, SAM)
		self.assertAlmostEqual((action.run_at - datetime.now(timezone.utc)).total_seconds(), GRACE.total_seconds(), delta=60)
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_a_boost_that_ended_while_the_bot_was_offline(self) :
		await self.start()
		self.members[SAM].premium_since = None
		await Tracking.compare(self.guild)
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_boosters_from_before_get_them_too(self) :
		self.member(since=OLD)
		await Tracking.compare(self.guild)
		await self.drain()
		self.assertEqual(self.held(), [GOLD])

	async def test_running_early_is_harmless(self) :
		"""As /gdpr removal does: the action runs at once."""
		await self.start(ALEX)
		await self.end(ALEX)
		self.members[ALEX].premium_since = NOW  # boosts again, but the event hasn't come yet
		await self.start(SAM)
		await self.end(SAM)
		for member_id in (SAM, ALEX) :
			self.assertEqual(Registry.erase(member_id), [])
		await self.after(timedelta(minutes=1))
		self.assertEqual((self.held(SAM), self.held(ALEX)), ([], [GOLD]))
		self.assertEqual(Scheduler.pending(GUILD), [])

	async def test_leaving_the_server(self) :
		await self.start()
		await self.leave()
		self.assertEqual(Scheduler.pending(GUILD), [], "nothing to take away")
		self.member()
		await self.start()
		await self.end()
		del self.members[SAM]
		await self.after(GRACE)
		self.assertEqual(Scheduler.pending(GUILD), [])

	async def test_perks_are_taken_back_with_the_module_off(self) :
		await self.start()
		self.switch(False)
		await self.end()
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_a_role_that_was_swapped_during_the_grace_period(self) :
		await self.start()
		await self.end()
		ConfigData().set_id_list(GUILD, ConfigMapping.BOOST_PERK_ROLES, {SHINY})
		await self.after(GRACE)
		self.assertEqual(self.held(), [], "it takes what was a perk when the boost ended")

	async def test_other_roles_stay(self) :
		self.member(SAM, None, SHINY)
		await self.start()
		await self.end()
		await self.after(GRACE)
		self.assertEqual(self.held(), [SHINY])


class TestProblems(PerkCase) :

	async def test_a_role_that_became_unsafe_is_not_given(self) :
		self.roles[GOLD]._permissions = discord.Permissions(ban_members=True).value
		await self.start()
		self.assertEqual(self.held(), [])
		self.assertIn("too powerful", self.logged())

	async def test_an_unsafe_role_is_still_taken_back(self) :
		await self.start()
		self.roles[GOLD]._permissions = discord.Permissions(ban_members=True).value
		await self.end()
		await self.after(GRACE)
		self.assertEqual(self.held(), [])

	async def test_staff_hear_when_a_role_cant_be_taken_back(self) :
		await self.start()
		await self.end()
		self.roles[GOLD].position = 50
		await self.after(GRACE)
		self.assertIn(f"couldn't take <@&{GOLD}> from <@{SAM}>", self.logged())
		self.notify.assert_awaited_once()

	async def test_discord_refuses(self) :
		self.member().add_roles.side_effect = http_error(403)
		await self.start()
		self.assertIn("didn't let me give **Gold**", self.logged())

	async def test_tried_again_when_discord_doesnt_answer(self) :
		await self.start()
		await self.end()
		self.guild.fetch_member.side_effect = http_error(503)
		with self.assertLogs(level="WARNING") :
			await self.after(GRACE)
		action, = Scheduler.pending(GUILD, KIND, SAM)
		self.assertEqual((action.details, self.held()), ({"roles" : [GOLD], "tries" : 1}, [GOLD]))
		self.guild.fetch_member.side_effect = self.fetch
		await self.after(timedelta(hours=1, minutes=1))
		self.assertEqual((self.held(), Scheduler.pending(GUILD)), ([], []))

	async def test_it_gives_up_after_a_day(self) :
		action = SimpleNamespace(guild_id=GUILD, target_id=SAM, details={"tries" : Perks.MAX_TRIES})
		with self.assertLogs(level="ERROR") :
			Perks._try_later(action)
		self.assertEqual(Scheduler.pending(GUILD), [])

	async def test_an_outage_waits_and_a_server_the_bot_left_doesnt(self) :
		await self.start()
		await self.end()
		self.guild.unavailable = True
		await self.after(GRACE)
		self.assertEqual(len(Scheduler.pending(GUILD)), 1)
		self.bot.get_guild = lambda i : None
		await self.after(timedelta(hours=2))
		self.assertEqual(ScheduledActionTransactions().pending(GUILD), [])


class TestSettings(PerkCase) :

	def setUp(self) :
		super().setUp()
		self.staff = self.member(STAFF)
		self.owner = self.member(OWNER)

	def chosen(self) -> set[int] :
		return ConfigData().get_id_list(GUILD, ConfigMapping.BOOST_PERK_ROLES)

	def pick(self, *roles: int, by=None) -> None :
		Perks.set_roles(by or self.staff, [self.roles[role] for role in roles])

	async def test_changing_the_list_changes_the_boosters(self) :
		self.member(SAM, OLD, GOLD)
		self.member(ALEX, None)
		self.pick(SHINY)
		await self.drain()
		self.assertEqual((self.chosen(), self.held(SAM), self.held(ALEX)), ({SHINY}, [SHINY], []))

	async def test_unsafe_roles_are_refused(self) :
		self.guild.channels = [channel := MagicMock(mention="<#9>")]
		channel.overwrites_for.return_value = discord.PermissionOverwrite()
		with self.assertRaisesRegex(Refused, "not below Community Weaver's") :
			self.pick(GOLD, HIGH, by=self.owner)
		self.roles[SHINY]._permissions = discord.Permissions(manage_messages=True).value
		with self.assertRaisesRegex(Refused, "staff permissions") :
			self.pick(GOLD, SHINY)
		self.roles[SHINY]._permissions = 0
		channel.overwrites_for.return_value = discord.PermissionOverwrite(manage_channels=True)
		with self.assertRaisesRegex(Refused, "<#9>") :
			self.pick(GOLD, SHINY)
		self.assertEqual(self.chosen(), {GOLD})

	async def test_only_roles_below_your_own(self) :
		with self.assertRaisesRegex(Refused, "highest role") :
			self.pick(GOLD, STAFF_ROLE)
		self.pick(GOLD, STAFF_ROLE, by=self.owner)
		with self.assertRaisesRegex(Refused, "highest role") :
			self.pick(GOLD)
		self.pick(GOLD, SHINY, STAFF_ROLE)
		self.assertEqual(self.chosen(), {GOLD, SHINY, STAFF_ROLE}, "roles that don't change aren't in the way")

	async def test_give_missing_roles(self) :
		self.member(SAM, OLD)
		self.member(ALEX, OLD, GOLD)
		self.assertEqual(Perks.give_again(self.guild), 1)
		await self.drain()
		self.assertEqual((self.held(SAM), self.held(ALEX)), ([GOLD], [GOLD]))
		self.assertEqual(Perks.give_again(self.guild), 0)

	async def test_a_deleted_role_leaves_the_list(self) :
		await self.cog.on_guild_role_delete(self.roles[GOLD])
		self.assertEqual(self.chosen(), set())


class TestPanel(PerkCase) :

	def setUp(self) :
		super().setUp()
		self.staff = self.member(STAFF)

	def interaction(self, user=None) :
		return SimpleNamespace(user=user or self.staff, guild=self.guild, channel=MagicMock(),
		                       response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock()),
		                       followup=SimpleNamespace(send=AsyncMock()))

	async def test_setup(self) :
		"""Opening it also gives current boosters their roles."""
		self.member(SAM, OLD)
		interaction = self.interaction()
		with patch("modules.Boosts.send_response", AsyncMock()) as send :
			await self.cog.setup_.callback(self.cog, interaction)
		self.assertIn(f"<@&{GOLD}>", send.await_args.args[1])
		self.assertIn("as an exemption", send.await_args.args[1])
		self.assertTrue(send.await_args.kwargs["ephemeral"])
		self.assertEqual([d.id for d in send.await_args.kwargs["view"].perks.default_values], [GOLD])
		await self.drain()
		self.assertEqual(self.held(SAM), [GOLD])

	async def test_picking_roles(self) :
		panel, interaction = BoostPanel(self.staff), self.interaction()
		await panel.perks.callback.callback(panel, interaction, SimpleNamespace(values=[self.roles[HIGH]]))
		self.assertIn("highest role", interaction.followup.send.await_args.args[0])
		self.assertEqual([d.id for d in interaction.response.edit_message.await_args.kwargs["view"].perks.default_values],
		                 [GOLD], "the menu goes back to what is saved")
		interaction = self.interaction()
		await panel.perks.callback.callback(panel, interaction, SimpleNamespace(values=[]))
		interaction.followup.send.assert_not_awaited()
		self.assertIn("Extra roles: none", interaction.response.edit_message.await_args.kwargs["content"])

	async def test_problems_show(self) :
		self.roles[GOLD].position = 50
		self.assertIn("⚠️ **Gold** is not below", summary(self.guild))

	async def test_who_may_use_it(self) :
		panel, interaction = BoostPanel(self.staff), self.interaction()
		self.assertTrue(await panel.interaction_check(interaction))
		self.assertFalse(await panel.interaction_check(self.interaction(self.member(SAM))))
		self.staff.guild_permissions = discord.Permissions.none()
		self.assertFalse(await panel.interaction_check(interaction))
		interaction.response.send_message.assert_awaited_once()

	async def test_the_module_switch(self) :
		self.switch(False)
		with self.assertRaises(Modules.ModuleDisabled) :
			await self.cog.interaction_check(self.interaction())


if __name__ == "__main__" :
	unittest.main()
