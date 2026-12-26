"""Tests for role sync in a server network (classes/networks/RoleSync.py, listeners/NetworkRoles.py, tasks/NetworkTask.py,
runbook item 18-2).

One way from the home server, never to someone who still has to verify, never a role that makes someone staff, and never
a role taken because Discord had a problem.
"""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database

# Importing the cog runs AccessControl() through its premium check, which reads the staff table.
create_bot_database()

import tests.test_modules.api_helpers as api_helpers  # noqa: E402
from classes.automation.common import Refused  # noqa: E402
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.PermissionChecks import ERROR  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.networks import Networks, RoleSync  # noqa: E402
from classes.networks.RoleSync import sync_now  # noqa: E402
from classes.permissions import ModuleChecks  # noqa: E402
from classes.permissions.Overrides import bits  # noqa: E402
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions  # noqa: E402
from database.transactions.NetworkTransactions import NetworkError, NetworkTransactions  # noqa: E402
from database.transactions.RoleSyncTransactions import MAX_PAIRS, RoleSyncTransactions  # noqa: E402
from database.transactions.StaffScopeTransactions import StaffScopeTransactions  # noqa: E402
from listeners import MemberJoins  # noqa: E402
from modules.Network import NetworkCommands, _pairs, _roles_there  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from tasks.NetworkTask import NetworkTask  # noqa: E402
from tests.test_modules.api_helpers import GUILD, ROLE, SetupApiTestCase, channel, role  # noqa: E402
from tests.test_modules.network_helpers import ALEX, BOT_POSITION, CLUB, FOREIGN, HOME, NetworkCase, OWNER, SAM, SHOP, \
	STRANGER, http_error  # noqa: E402

GOLD, SILVER, PLAIN = 1001, 1002, 1003
VIP, FRIEND, VERIFIED, HIGH = 2001, 2002, 2003, 2004
MEMBER_OF_CLUB = 3001


class SyncCase(NetworkCase) :
	"""The home server and two others. Gold at home gives VIP in the shop and a role in the club."""

	def setUp(self) :
		super().setUp()
		self.gold, self.silver = role(self.home, GOLD, 1, name="Gold"), role(self.home, SILVER, 2, name="Silver")
		role(self.home, PLAIN, 3)
		self.vip, self.friend = role(self.shop, VIP, 1, name="VIP"), role(self.shop, FRIEND, 2, name="Friend")
		self.verified = role(self.shop, VERIFIED, 3, name="Verified")
		role(self.shop, HIGH, BOT_POSITION + 1, name="High")
		self.clubber = role(self.club, MEMBER_OF_CLUB, 1, name="Clubber")
		self.net = self.network(self.shop, self.club)
		self.pair(GOLD, SHOP, VIP)
		self.pair(GOLD, CLUB, MEMBER_OF_CLUB)
		self.notify = self.start(patch.object(RoleSync.PermissionNotice, "notify", AsyncMock()))
		self.home.fetch_member = AsyncMock(side_effect=self.fetch)

	def pair(self, home_role: int, server_id: int, role_id: int) :
		return RoleSyncTransactions().add(self.net.id, home_role, server_id, role_id, OWNER)

	def pairs(self, server_id: int = SHOP) -> list[tuple[int, int]] :
		return [(pair.home_role_id, pair.target_role_id) for pair in RoleSyncTransactions().for_target(self.net.id, server_id)]

	def fetch(self, user_id: int) :
		if found := self.home.get_member(user_id) :
			return found
		raise http_error(404)

	async def change(self, member, *roles, pending: bool | None = None) -> None :
		"""The member's roles become these, as Discord tells the bot."""
		before = copy.copy(member)
		before.id, before.guild, before.bot = member.id, member.guild, member.bot
		before.roles, before.pending = list(member.roles), member.pending
		before.get_role = lambda i : discord.utils.get(before.roles, id=i)
		member.roles = [member.guild.default_role, *roles]
		if pending is not None :
			member.pending = pending
		await self.listener.on_member_update(before, member)

	async def leave(self, member, user=None) -> None :
		member.guild.members.remove(member)
		await self.listener.on_raw_member_remove(SimpleNamespace(guild_id=member.guild.id, user=user or member))

	def verify_with(self, value) -> None :
		ConfigData().add_key(SHOP, ConfigMapping.NETWORK_VERIFIED_ROLE, value, overwrite=True)

	@staticmethod
	def held(member) -> list[int] :
		return [role.id for role in member.roles if not role.is_default()]


class TestRoleChanges(SyncCase) :

	async def test_they_reach_every_server_the_member_is_in(self) :
		sam, there, club = self.person(self.home), self.person(self.shop), self.person(self.club)
		alex = self.person(self.shop, ALEX)
		await self.change(sam, self.gold)
		self.assertEqual(await self.drain(), 2)
		self.assertEqual((self.held(there), self.held(club), self.held(alex)), ([VIP], [MEMBER_OF_CLUB], []))
		await self.change(sam)
		await self.drain()
		self.assertEqual((self.held(there), self.held(club)), ([], []))

	async def test_nothing_is_queued_for_other_changes(self) :
		sam = self.person(self.home, SAM, self.gold)
		self.person(self.shop)
		await self.change(sam, self.gold, self.home.get_role(PLAIN))
		await self.change(sam, self.gold)
		with patch.object(RoleSync, "NetworkTransactions") as database :
			await self.change(sam, self.gold)
		database.assert_not_called()
		self.assertTrue(Queue().empty())

	async def test_a_member_who_is_nowhere_else_costs_nothing(self) :
		await self.change(self.person(self.home), self.gold)
		self.assertTrue(Queue().empty())

	async def test_two_pairs_for_one_role(self) :
		self.pair(SILVER, SHOP, VIP)
		sam, there = self.person(self.home), self.person(self.shop)
		await self.change(sam, self.gold, self.silver)
		await self.drain()
		await self.change(sam, self.silver)
		await self.drain()
		self.assertEqual(self.held(there), [VIP], "silver still gives it")
		there.remove_roles.assert_not_called()
		await self.change(sam)
		await self.drain()
		self.assertEqual(self.held(there), [])

	async def test_what_counts_is_how_it_is_when_the_task_runs(self) :
		sam, there = self.person(self.home), self.person(self.shop, SAM, self.vip)
		sam.roles.append(self.gold)
		await self.change(sam)
		await self.change(sam, self.gold)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])
		there.remove_roles.assert_not_called()

	async def test_a_role_given_by_hand_stays_until_the_home_role_is_lost(self) :
		sam, there = self.person(self.home), self.person(self.shop, SAM, self.vip, self.friend)
		await self.change(sam, self.silver)
		await self.change(sam)
		await self.drain()
		self.assertEqual(self.held(there), [VIP, FRIEND])

	async def test_it_goes_one_way_and_never_in_circles(self) :
		"""Also when the database has a pair that points back to the home server."""
		RoleSyncTransactions().add(self.net.id, VIP, HOME, GOLD, OWNER)
		sam, there = self.person(self.home), self.person(self.shop)
		await self.change(there, self.vip)
		await self.change(there)
		self.assertTrue(Queue().empty())
		self.pair(VIP, SHOP, FRIEND)
		await self.change(there, self.vip)
		await self.change(sam, self.gold)
		await self.drain()
		self.assertEqual((self.held(sam), self.held(there)), ([GOLD], [VIP]))
		await RoleSync.catch_up(self.bot)
		await self.drain()
		self.assertEqual(self.held(sam), [GOLD])

	async def test_bots_are_left_alone(self) :
		robot, there = self.person(self.home), self.person(self.shop)
		robot.bot = there.bot = True
		await self.change(robot, self.gold)
		self.assertTrue(Queue().empty())
		self.assertEqual(RoleSync.missing(self.home, self.shop, RoleSyncTransactions().for_network(self.net.id)), ([], 0))


class TestPaused(SyncCase) :

	async def after(self, change) -> list[int] :
		"""Sam gets Gold, and before the queue comes to it something changes. What Sam has in the shop then."""
		sam, there = self.person(self.home), self.person(self.shop)
		await self.change(sam, self.gold)
		change()
		await self.drain()
		return self.held(there)

	async def test_another_owner(self) :
		self.assertEqual(await self.after(lambda : self.sold(self.shop)), [])
		self.assertEqual(NetworkTransactions().member_ids(self.net.id), [HOME, CLUB])
		self.assertEqual(self.pairs(), [], "its pairs went with it")
		self.assertEqual(len(self.pairs(CLUB)), 1)

	async def test_another_owner_that_only_discord_knows(self) :
		self.assertEqual(await self.after(lambda : self.owners.update({SHOP : STRANGER})), [])

	async def test_another_owner_of_the_home_server(self) :
		self.assertEqual(await self.after(lambda : self.sold(self.home)), [])
		self.assertEqual(len(self.pairs()), 1)

	async def test_premium_and_modules(self) :
		for number, change in enumerate((lambda : self.premium(), lambda : self.switch(False, SHOP),
		                                 lambda : self.switch(False, HOME))) :
			with self.subTest(number) :
				self.assertEqual(await self.after(change), [])
				self.assertEqual(len(self.pairs()), 1)
				self.premium(HOME)
				self.switch(True, HOME, SHOP)
				for guild in (self.home, self.shop) :
					guild.members.remove(guild.get_member(SAM))

	async def test_no_pair_any_more(self) :
		pair, *_ = RoleSyncTransactions().for_target(self.net.id, SHOP)
		self.assertEqual(await self.after(lambda : RoleSyncTransactions().remove(self.net.id, pair.id)), [])

	async def test_it_goes_on_when_the_network_works_again(self) :
		self.assertEqual(await self.after(self.premium), [])
		self.premium(HOME)
		await RoleSync.catch_up(self.bot)
		await self.drain()
		self.assertEqual(self.held(self.shop.get_member(SAM)), [VIP])


class TestVerified(SyncCase) :
	"""AgeVerifier goes first."""

	async def join(self, user_id: int = SAM, *roles, pending: bool = False) :
		there = self.person(self.shop, user_id, *roles)
		there.pending = pending
		await MemberJoins.MemberJoins(self.bot).on_member_join(there)
		return there

	async def test_without_a_verified_role_joiners_get_their_roles(self) :
		self.person(self.home, SAM, self.gold)
		there = await self.join()
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_joiners_wait_for_the_verified_role(self) :
		self.verify_with(VERIFIED)
		self.person(self.home, SAM, self.gold)
		there = await self.join()
		await self.drain()
		self.assertEqual(self.held(there), [])
		await self.change(there, self.friend)
		await self.drain()
		self.assertEqual(self.held(there), [FRIEND])
		await self.change(there, self.verified)
		await self.drain()
		self.assertEqual(self.held(there), [VERIFIED, VIP])

	async def test_role_changes_at_home_wait_too(self) :
		self.verify_with(VERIFIED)
		sam, there = self.person(self.home), self.person(self.shop)
		await self.change(sam, self.gold)
		await self.drain()
		self.assertEqual(self.held(there), [])
		there.roles.append(self.vip)  # taking doesn't wait
		await self.change(sam)
		await self.drain()
		self.assertEqual(self.held(there), [])

	async def test_a_verified_role_that_is_gone_means_nobody(self) :
		self.person(self.home, SAM, self.gold)
		for value in (99999, "", "Verified", "²", 0) :
			with self.subTest(value=value) :
				self.verify_with(value)
				there = await self.join()
				await RoleSync.sync_member(self.bot, self.net.id, SHOP, SAM)
				await RoleSync.catch_up(self.bot)
				await self.drain()
				self.assertEqual(self.held(there), [])
				self.assertIn("nobody gets synced roles", RoleSync.verified_problem(self.shop))
				self.shop.members.remove(there)

	async def test_a_deleted_verified_role_stays_in_the_settings(self) :
		self.verify_with(VERIFIED)
		self.shop.roles.remove(self.verified)
		await self.listener.on_guild_role_delete(self.verified)
		self.assertEqual(RoleSync.verified_id(SHOP), VERIFIED)

	async def test_a_setting_that_cannot_be_read(self) :
		self.person(self.home, SAM, self.gold)
		there = self.person(self.shop)
		with patch.object(RoleSync.ConfigData(), "get_guild", side_effect=RuntimeError("no database")) :
			with self.assertRaises(RuntimeError) :
				RoleSync.waits(there)

	async def test_the_rules_screening(self) :
		self.person(self.home, SAM, self.gold)
		there = await self.join(pending=True)
		await self.drain()
		self.assertEqual(self.held(there), [])
		await self.change(there, pending=False)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_choosing_it(self) :
		owner = self.owner(self.shop)
		with self.assertRaisesRegex(Refused, "in a role pair") :
			RoleSync.set_verified(owner, self.vip)
		with self.assertRaisesRegex(Refused, "Everyone has") :
			RoleSync.set_verified(owner, self.shop.default_role)
		with self.assertRaisesRegex(Refused, "Only the server owner") :
			RoleSync.set_verified(self.person(self.shop, SAM, permissions=discord.Permissions.all()), self.verified)
		RoleSync.set_verified(owner, self.verified)
		self.assertEqual(RoleSync.verified_id(SHOP), VERIFIED)
		RoleSync.set_verified(owner, None)
		self.assertIsNone(RoleSync.verified_id(SHOP))


class TestLeaving(SyncCase) :

	async def test_who_leaves_the_home_server_loses_the_synced_roles(self) :
		sam = self.person(self.home, SAM, self.gold)
		there, club = self.person(self.shop, SAM, self.vip, self.friend), self.person(self.club, SAM, self.clubber)
		await self.leave(sam)
		await self.drain()
		self.assertEqual((self.held(there), self.held(club)), ([FRIEND], []))
		self.home.fetch_member.assert_awaited_with(SAM)

	async def test_a_role_that_the_home_server_did_not_give_stays(self) :
		sam, there = self.person(self.home, SAM, self.silver), self.person(self.shop, SAM, self.vip)
		await self.leave(sam)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_someone_the_bot_did_not_have_in_memory(self) :
		there, sam = self.person(self.shop, SAM, self.vip), self.person(self.home)
		await self.leave(sam, MagicMock(spec=discord.User, id=SAM, bot=False))
		await self.drain()
		self.assertEqual(self.held(there), [])

	async def test_nothing_is_taken_when_discord_says_otherwise_or_nothing(self) :
		for answer in (http_error(500), http_error(403), None) :
			with self.subTest(answer=answer) :
				sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
				self.home.fetch_member.side_effect = answer
				self.home.fetch_member.return_value = sam  # still a member, with the role
				await self.leave(sam)
				await self.drain()
				self.assertEqual(self.held(there), [VIP])
				self.shop.members.remove(there)
		self.assertIn("didn't tell me", self.logged(self.home))

	async def test_another_role_still_gives_it_to_someone_the_bot_does_not_know(self) :
		self.pair(SILVER, SHOP, VIP)
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		back = SimpleNamespace(roles=[self.home.default_role, self.silver])
		self.home.fetch_member.side_effect = lambda _ : back
		await self.leave(sam)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])
		there.remove_roles.assert_not_called()

	async def test_discord_stops_answering_halfway(self) :
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		self.home.fetch_member.side_effect = [http_error(404), http_error(500)]
		await self.leave(sam)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_not_during_an_outage(self) :
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		await self.leave(sam)
		self.home.unavailable = True
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_back_already_without_the_role(self) :
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		await self.leave(sam)
		self.person(self.home)
		await self.drain()
		self.assertEqual(self.held(there), [])

	async def test_members_who_are_not_in_memory_never_count_as_gone(self) :
		"""The bot doesn't know everyone at home: catching up takes nothing from anyone."""
		there = self.person(self.shop, SAM, self.vip)
		self.home.chunked = False
		await RoleSync.catch_up(self.bot)
		await RoleSync.sync_member(self.bot, self.net.id, SHOP, SAM)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_leaving_another_server_does_nothing(self) :
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		await self.leave(there)
		self.assertTrue(Queue().empty())
		self.assertEqual(self.held(sam), [GOLD])


class TestUnsafeRoles(SyncCase) :

	def why(self, target) -> str | None :
		return RoleSync.target_problem(target)

	async def test_refused_when_the_pair_is_made(self) :
		staff = role(self.shop, 2010, 4, bits("kick_members"), name="Helpers")
		managed = role(self.shop, 2011, 4, managed=True)
		grouped, booster = role(self.shop, 2012, 4), role(self.shop, 2013, 4)
		StaffScopeTransactions().set_role(SHOP, grouped.id, StaffScopes.MODERATOR, commands="cases.warn", channels=None)
		StaffScopes.clear_cache()
		BoosterRoleTransactions().save(SHOP, ALEX, booster.id)
		self.verify_with(VERIFIED)
		for target, says in ((staff, "too powerful"), (managed, "only Discord"), (grouped, "staff group"), (booster, "boosts"),
		                     (self.verified, "verified role"), (self.shop.get_role(HIGH), "not below"),
		                     (self.shop.default_role, "Everyone")) :
			with self.subTest(says), self.assertRaisesRegex(Refused, says) :
				await RoleSync.add_pair(self.bot, self.owner(), self.silver, SHOP, target.id)
		with self.assertRaisesRegex(Refused, "Everyone has") :
			await RoleSync.add_pair(self.bot, self.owner(), self.home.default_role, SHOP, FRIEND)
		self.assertEqual(self.pairs(), [(GOLD, VIP)])

	async def test_staff_permissions_in_one_channel(self) :
		room = channel(self.shop, discord.TextChannel, 7001)
		room.overwrites_for = lambda target : discord.PermissionOverwrite(manage_messages=target.id == VIP or None)
		self.assertIn("<#7001>", self.why(self.vip))

	async def test_checked_again_when_it_is_given(self) :
		sam, there = self.person(self.home), self.person(self.shop)
		self.vip._permissions = bits("ban_members")
		await self.change(sam, self.gold)
		await self.drain()
		self.assertEqual(self.held(there), [])
		self.assertIn("didn't get an automatic role", self.logged(self.shop))
		self.assertEqual(self.logged(self.home), "")

	async def test_a_verified_role_picked_later_is_not_given_or_taken(self) :
		"""The dashboard can write the setting without asking."""
		self.verify_with(VIP)
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		await self.change(sam)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])

	async def test_discord_refuses(self) :
		sam, there = self.person(self.home), self.person(self.shop)
		there.add_roles.side_effect = http_error(403)
		await self.change(sam, self.gold)
		await self.drain()
		self.assertIn("Discord didn't let me give **VIP**", self.logged(self.shop))
		there.roles.append(self.vip)
		there.remove_roles.side_effect = http_error(500)
		await self.change(sam)
		await self.drain()
		self.assertIn("please do it yourself", self.logged(self.shop))

	async def test_the_bot_lost_its_place(self) :
		sam = self.person(self.home)
		self.person(self.shop)
		self.shop.me.top_role = self.shop.default_role
		await self.change(sam, self.gold)
		await self.drain()
		self.notify.assert_awaited_once()


class TestPairs(SyncCase) :

	async def test_only_the_owner_in_the_home_server(self) :
		staff = self.person(self.home, SAM, permissions=discord.Permissions.all())
		with self.assertRaisesRegex(Refused, "Only the server owner") :
			await RoleSync.add_pair(self.bot, staff, self.silver, SHOP, FRIEND)
		with self.assertRaisesRegex(Refused, "home server") :
			await RoleSync.add_pair(self.bot, self.owner(self.shop), self.friend, CLUB, MEMBER_OF_CLUB)
		for change in (lambda : RoleSync.remove_pair(self.bot, staff, 1), lambda : RoleSync.pairs_of(staff)) :
			with self.assertRaisesRegex(Refused, "Only the server owner") :
				change()

	async def test_only_servers_of_the_network(self) :
		strange = role(self.foreign, 4001, 1)
		for server_id in (FOREIGN, HOME, 999) :
			with self.assertRaisesRegex(Refused, "Pick another server") :
				await RoleSync.add_pair(self.bot, self.owner(), self.silver, server_id, strange.id)
		with self.assertRaisesRegex(Refused, "isn't in the other server") :
			await RoleSync.add_pair(self.bot, self.owner(), self.silver, SHOP, strange.id)

	async def test_limits(self) :
		with self.assertRaisesRegex(Refused, "a pair already") :
			await RoleSync.add_pair(self.bot, self.owner(), self.gold, SHOP, VIP)
		for number in range(MAX_PAIRS - 1) :
			self.pair(9000 + number, SHOP, VIP)
		with self.assertRaisesRegex(Refused, "at most 25") :
			await RoleSync.add_pair(self.bot, self.owner(), self.silver, SHOP, FRIEND)
		with self.assertRaises(NetworkError) :
			self.pair(GOLD, FOREIGN, 1)

	async def test_removing_one_keeps_the_roles(self) :
		there = self.person(self.shop, SAM, self.vip)
		self.person(self.home, SAM, self.gold)
		pair, *_ = RoleSyncTransactions().for_target(self.net.id, SHOP)
		RoleSync.remove_pair(self.bot, self.owner(), pair.id)
		await RoleSync.catch_up(self.bot)
		await self.drain()
		self.assertEqual(self.held(there), [VIP])
		with self.assertRaisesRegex(Refused, "no such") :
			RoleSync.remove_pair(self.bot, self.owner(), pair.id)

	async def test_a_deleted_role(self) :
		"""Members lose the home role with it, but nobody took it from them."""
		sam, there = self.person(self.home, SAM, self.gold), self.person(self.shop, SAM, self.vip)
		await self.change(sam)
		self.home.roles.remove(self.gold)
		await self.listener.on_guild_role_delete(self.gold)
		await self.drain()
		self.assertEqual((self.pairs(), self.pairs(CLUB)), ([], []))
		self.assertEqual(self.held(there), [VIP])
		self.assertIn("2 role pair(s)", self.logged(self.home))

	async def test_servers_that_leave_take_their_pairs_along(self) :
		Networks.remove(self.bot, self.owner(), SHOP)
		self.assertEqual((self.pairs(), len(self.pairs(CLUB))), ([], 1))
		Networks.delete(self.bot, self.owner())
		self.assertEqual(self.pairs(CLUB), [])


class TestCatchingUp(SyncCase) :

	def crowd(self, count: int) -> list :
		return [(self.person(self.home, 6000 + i, self.gold), self.person(self.shop, 6000 + i))[1] for i in range(count)]

	async def test_everyone_gets_the_role_one_at_a_time_in_the_low_lane(self) :
		people = self.crowd(5)
		self.person(self.shop, ALEX, self.vip)
		told = AsyncMock()
		job = await sync_now(self.bot, self.net.id, SHOP, told)
		self.assertEqual(job.total, 5)
		for done in range(1, 6) :
			self.assertEqual((len(Queue().low_priority_queue), len(Queue().get_queue_items())), (1, 1))
			await Queue().start()
			self.assertEqual(sum(self.held(person) == [VIP] for person in people), done)
		self.assertTrue(Queue().empty())
		self.assertIn("Members who got a role: 5", told.await_args.args[0])
		self.assertEqual(self.held(self.shop.get_member(ALEX)), [VIP], "nothing is taken")

	async def test_progress(self) :
		self.crowd(3)
		told = AsyncMock()
		with patch.object(RoleSync, "PROGRESS_EVERY", -1) :
			await sync_now(self.bot, self.net.id, SHOP, told)
			await self.drain()
		texts = [call.args[0] for call in told.await_args_list]
		self.assertIn("1 of 3 members done", texts[0])
		self.assertIn("is up to date", texts[-1])

	async def test_when_the_answer_can_no_longer_be_changed(self) :
		self.crowd(1)
		await sync_now(self.bot, self.net.id, SHOP, AsyncMock(side_effect=http_error(401)))
		await self.drain()
		self.assertIn("Members who got a role: 1", self.logged(self.home))

	async def test_members_who_wait_are_counted(self) :
		self.verify_with(VERIFIED)
		self.crowd(2)[0].roles.append(self.verified)
		job = await sync_now(self.bot, self.net.id, SHOP, AsyncMock())
		self.assertEqual((job.total, job.waiting), (1, 1))
		self.assertIn("have to verify", job.result())

	async def test_it_costs_no_requests_when_nobody_misses_anything(self) :
		self.person(self.home, SAM, self.gold)
		self.person(self.shop, SAM, self.vip)
		await RoleSync.catch_up(self.bot)
		self.assertTrue(Queue().empty())

	async def test_it_stops_when_the_network_is_paused(self) :
		people, told = self.crowd(3), AsyncMock()
		await sync_now(self.bot, self.net.id, SHOP, told)
		await Queue().start()
		self.premium()
		await self.drain()
		self.assertEqual(sum(self.held(person) == [VIP] for person in people), 1)
		self.assertIn("no premium", told.await_args.args[0])

	async def test_a_problem_is_told_once_and_not_for_every_member(self) :
		for person in self.crowd(4) :
			person.add_roles.side_effect = http_error(403)
		await sync_now(self.bot, self.net.id, SHOP)
		await self.drain()
		self.assertEqual(self.post.call_count, 1)

	async def test_an_error_does_not_leave_it_hanging(self) :
		self.crowd(2)
		await sync_now(self.bot, self.net.id, SHOP)
		with patch.object(RoleSync, "_give", side_effect=RuntimeError("bug")), self.assertLogs(level="ERROR") :
			await self.drain()
		self.assertEqual(RoleSync._busy, {})
		await RoleSync.catch_up(self.bot)
		await self.drain()
		self.assertEqual(RoleSync.missing(self.home, self.shop, RoleSyncTransactions().for_network(self.net.id)), ([], 0))

	async def test_not_twice_at_the_same_time(self) :
		self.crowd(2)
		await RoleSync.catch_up(self.bot)
		await RoleSync.catch_up(self.bot)
		self.assertEqual(len(Queue().get_queue_items()), 1)
		self.empty_queue()  # /restart_queue with empty
		RoleSync._busy[SHOP] -= RoleSync.GONE_AFTER + 1
		await RoleSync.catch_up(self.bot)
		self.assertEqual(len(Queue().get_queue_items()), 1)

	async def test_the_task_does_it_after_a_start_and_every_hour(self) :
		with patch.object(RoleSync, "catch_up", AsyncMock()) as catch_up, patch.object(NetworkTask.catch_up, "start") :
			task = NetworkTask(self.bot)
			await task.catch_up.coro(task)
			catch_up.side_effect = RuntimeError("no database")
			with self.assertLogs(level="ERROR") :
				await task.catch_up.coro(task)
		self.assertEqual(NetworkTask.catch_up.hours, 1)


class TestCommands(SyncCase) :

	def setUp(self) :
		super().setUp()
		self.cog = NetworkCommands(self.bot)

	async def test_add(self) :
		self.person(self.home, SAM, self.silver)
		there = self.person(self.shop)
		interaction = self.interaction()
		answer = await self.run_command(self.cog.rolesync_add, interaction, home_role=self.silver, server=str(SHOP),
		                                target_role=str(FRIEND))
		self.assertIn("now gives **Friend** in **Server 280**", answer)
		self.assertIn("there now: 1", answer)
		self.assertIn("/network verified", answer)
		await self.drain()
		self.assertIn("Members who got a role: 1", self.answers(interaction))
		self.assertEqual(self.held(there), [FRIEND])
		refused = await self.run_command(self.cog.rolesync_add, self.interaction(), home_role=self.silver, server="x", target_role="y")
		self.assertIn("Pick another server", refused)

	async def test_list(self) :
		self.person(self.shop, SAM, self.vip)
		self.vip._permissions = bits("ban_members")
		self.verify_with(99999)
		answer = await self.run_command(self.cog.rolesync_list, self.interaction())
		for text in ("**Gold** here gives **VIP** there", "Ban Members", "without a role here that gives it: 1", "verified role",
		             "**Clubber**") :
			self.assertIn(text, answer)
		self.assertIn("home server", await self.run_command(self.cog.rolesync_list, self.interaction(self.shop)))

	async def test_remove_and_verified(self) :
		choice, *_ = await _pairs(self.interaction(), "vip")
		self.assertEqual(choice.name, "Gold → VIP in Server 280")
		self.assertIn("Removed", await self.run_command(self.cog.rolesync_remove, self.interaction(), pair=choice.value))
		self.assertIn("no such", await self.run_command(self.cog.rolesync_remove, self.interaction(), pair="9" * 25))
		self.assertIn("once they have", await self.run_command(self.cog.verified, self.interaction(self.shop), role=self.verified))
		self.assertIn("without having to verify", await self.run_command(self.cog.verified, self.interaction(self.shop)))

	async def test_role_names_are_only_for_the_owner(self) :
		interaction = self.interaction()
		interaction.namespace = SimpleNamespace(server=str(SHOP))
		self.assertEqual({c.name for c in await _roles_there(interaction, "")}, {"VIP", "Friend", "Verified"})
		interaction.namespace.server = str(FOREIGN)
		self.assertEqual(await _roles_there(interaction, ""), [])
		staff = self.interaction(user=self.person(self.home, SAM, permissions=discord.Permissions.all()))
		staff.namespace = SimpleNamespace(server=str(SHOP))
		self.assertEqual((await _roles_there(staff, ""), await _pairs(staff, "")), ([], []))

	async def test_the_permission_check(self) :
		def problems(guild) :
			return [check.title for check in ModuleChecks.networks(guild) if check.status == ERROR]

		self.assertEqual((problems(self.home), problems(self.shop)), ([], []))
		self.vip._permissions = bits("ban_members")
		self.assertEqual((problems(self.home), problems(self.shop), problems(self.club)), (["Role sync"], ["Synced role"], []))
		self.assertNotIn("280", str([check.text for check in ModuleChecks.networks(self.home)]))
		self.verify_with(99999)
		self.assertIn("Verified role", problems(self.shop))


NET, OTHER, THERE = f"/networks/{GUILD}", api_helpers.OTHER, api_helpers.OTHER_ROLE


class TestPairRoutes(SetupApiTestCase) :

	def setUp(self) :
		super().setUp()
		Networks.reset()
		RoleSync.reset()
		self.guild.chunked = self.other.chunked = True
		self.app.state.bot.fetch_guild = AsyncMock(return_value=SimpleNamespace(owner_id=api_helpers.OWNER))
		self.addCleanup(NetworkCase.empty_queue)
		self.ok("POST", NET, {"name" : "Shops"})
		self.ok("POST", f"{NET}/servers", {"server_id" : str(OTHER)})
		self.new = {"home_role_id" : str(ROLE), "server_id" : str(OTHER), "role_id" : str(THERE)}

	def test_pairs(self) :
		made = self.ok("POST", f"{NET}/pairs", self.new)
		self.assertEqual(made["network"]["pairs"], [{**self.new, "id" : made["id"], "role_name" : f"role{THERE}", "problem" : None,
		                                             "extra" : 0}])
		self.assertEqual(self.ok("GET", f"/networks/{OTHER}")["network"]["pairs"], [])
		self.refused("POST", f"{NET}/pairs", self.new, says="a pair already")
		self.refused("POST", f"{NET}/pairs", self.new | {"home_role_id" : str(THERE)}, status=404)
		self.refused("POST", f"{NET}/pairs", self.new, user=api_helpers.STAFF, status=403)
		self.refused("DELETE", f"/networks/{OTHER}/pairs/{made['id']}", says="home server")
		self.assertEqual(self.ok("DELETE", f"{NET}/pairs/{made['id']}")["network"]["pairs"], [])
		self.refused("DELETE", f"{NET}/pairs/{made['id']}", status=404)

	def test_the_verified_role(self) :
		path = f"/networks/{OTHER}/verified"
		self.assertEqual(self.ok("PUT", path, {"role_id" : str(THERE)})["verified"], {"role_id" : str(THERE), "problem" : None})
		self.refused("POST", f"{NET}/pairs", self.new, says="verified role")
		self.refused("PUT", path, {"role_id" : None}, user=api_helpers.STAFF, status=403)
		self.refused("PUT", path, {"role_id" : str(ROLE)}, status=404)
		self.assertIsNone(self.ok("PUT", path, {"role_id" : None})["verified"]["role_id"])


if __name__ == "__main__" :
	unittest.main()
