"""Tests for linking servers (classes/networks/Networks.py, modules/Network.py, api/networks.py, runbook item 18-1).

Same owner always, 25 servers, one network per server, the home server's premium for all of them, and nobody hears about
a server that isn't theirs.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from database.database import create_bot_database

# Importing the cog runs AccessControl() through its premium check, which reads the staff table.
create_bot_database()

import tests.test_modules.api_helpers as api_helpers  # noqa: E402
from classes.automation.common import Refused  # noqa: E402
from classes.gdpr import Registry, Sources  # noqa: E402, F401
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.PermissionChecks import NOT_SET  # noqa: E402
from classes.networks import Networks  # noqa: E402
from classes.permissions import ModuleChecks  # noqa: E402, F401
from database.transactions.NetworkTransactions import MAX_MEMBERS, NetworkError, NetworkTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules.Network import NetworkCommands, _linked_servers, _servers_to_add  # noqa: E402
from tests.test_modules.api_helpers import GUILD, OTHER_ROLE, OTHER_TEXT, ROLE, SetupApiTestCase, \
	SetupApiTests, TEXT  # noqa: E402
from tests.test_modules.network_helpers import CLUB, FOREIGN, HOME, NetworkCase, OWNER, SHOP, STAFF, STRANGER, http_error  # noqa: E402
from views.buttons.ConfirmButtons import ConfirmButtons  # noqa: E402


def members(network) -> list[int] :
	return NetworkTransactions().member_ids(network.id)


class TestTables(NetworkCase) :

	def test_the_home_server_is_the_first_member(self) :
		network = self.network(self.club, self.shop)
		self.assertEqual(members(network), [HOME, CLUB, SHOP])
		self.assertEqual(NetworkTransactions().for_server(SHOP).id, network.id)
		self.assertIsNone(NetworkTransactions().for_server(FOREIGN))

	def test_one_network_per_server(self) :
		network = self.network(self.shop)
		with self.assertRaises(NetworkError) :
			NetworkTransactions().create("Second", OWNER, SHOP, OWNER)
		other = NetworkTransactions().create("Second", OWNER, CLUB, OWNER)
		with self.assertRaisesRegex(NetworkError, "another network") :
			NetworkTransactions().add_member(other.id, SHOP, OWNER)
		with self.assertRaisesRegex(NetworkError, "already in this network") :
			NetworkTransactions().add_member(network.id, SHOP, OWNER)

	def test_at_most_25_servers(self) :
		network = self.network()
		for number in range(MAX_MEMBERS - 1) :
			ServerTransactions().add(5000 + number, "", "S", 1, "")
			NetworkTransactions().add_member(network.id, 5000 + number, OWNER)
		with self.assertRaisesRegex(NetworkError, "at most 25") :
			NetworkTransactions().add_member(network.id, SHOP, OWNER)

	def test_a_server_can_only_be_taken_out_of_its_own_network(self) :
		network = self.network(self.shop)
		other = NetworkTransactions().create("Second", OWNER, CLUB, OWNER)
		self.assertFalse(NetworkTransactions().remove_member(other.id, SHOP))
		with self.assertRaisesRegex(NetworkError, "can't leave") :
			NetworkTransactions().remove_member(network.id, HOME)
		self.assertTrue(NetworkTransactions().remove_member(network.id, SHOP))

	def test_the_data_of_a_server_the_bot_left(self) :
		"""30 days after leaving, the server's row is deleted and everything about it goes with it."""
		network = self.network(self.shop, self.club)
		ServerTransactions().delete_permanent(SHOP)
		self.assertEqual(members(network), [HOME, CLUB])
		ServerTransactions().delete_permanent(HOME)
		self.assertIsNone(NetworkTransactions().get(network.id))
		self.assertIsNone(NetworkTransactions().for_server(CLUB), "so it can join another one")


class TestLinking(NetworkCase) :

	async def test_from_start_to_end(self) :
		network = await Networks.create(self.bot, self.owner(), "  My   shops ")
		self.assertEqual((network.name, network.owner_id, network.home_server_id), ("My shops", OWNER, HOME))
		await Networks.add(self.bot, self.owner(), SHOP)
		await Networks.add(self.bot, self.owner(self.shop), CLUB)
		self.assertEqual(members(network), [HOME, SHOP, CLUB])
		self.assertEqual(Networks.remove(self.bot, self.owner(), CLUB), "Server 380")
		Networks.remove(self.bot, self.owner(self.shop), SHOP)
		self.assertEqual(members(network), [HOME])
		self.assertEqual(Networks.delete(self.bot, self.owner()), "My shops")
		self.assertIsNone(NetworkTransactions().get(network.id))

	async def test_only_the_owner(self) :
		staff = self.person(self.home, STAFF, permissions=discord.Permissions.all())
		self.network(self.shop)
		for change in (Networks.create(self.bot, staff, "Mine"), Networks.add(self.bot, staff, CLUB)) :
			with self.assertRaisesRegex(Refused, "Only the server owner") :
				await change
		for change in (lambda : Networks.remove(self.bot, staff, SHOP), lambda : Networks.delete(self.bot, staff)) :
			with self.assertRaisesRegex(Refused, "Only the server owner") :
				change()

	async def test_a_server_of_someone_else_looks_like_one_that_does_not_exist(self) :
		network = self.network()
		answers = set()
		for server_id in (FOREIGN, 999999, 0) :
			with self.assertRaises(Refused) as refused :
				await Networks.add(self.bot, self.owner(), server_id)
			answers.add(str(refused.exception))
		self.assertEqual(answers, {Networks.NOT_YOURS})
		self.assertEqual(members(network), [HOME])

	async def test_discord_itself_is_asked_who_owns_it(self) :
		"""The bot thinks it's still theirs, Discord knows better."""
		network = self.network()
		self.owners[SHOP] = STRANGER
		with self.assertRaisesRegex(Refused, "couldn't find") :
			await Networks.add(self.bot, self.owner(), SHOP)
		self.bot.fetch_guild.side_effect = http_error(500)
		with self.assertRaisesRegex(Refused, "didn't tell me") :
			await Networks.add(self.bot, self.owner(), CLUB)
		self.assertEqual(members(network), [HOME])

	async def test_premium_of_the_home_server(self) :
		with self.assertRaisesRegex(Refused, "needs premium") :
			await Networks.create(self.bot, self.owner(self.shop), "Second")
		self.network(self.shop)
		self.premium(SHOP)
		with self.assertRaisesRegex(Refused, "needs premium") :
			await Networks.add(self.bot, self.owner(self.shop), CLUB)
		Networks.remove(self.bot, self.owner(), SHOP)  # taking it apart is always possible
		Networks.delete(self.bot, self.owner())

	async def test_names(self) :
		for name in ("  ", "x" * 101) :
			with self.assertRaisesRegex(Refused, "1 to 100") :
				await Networks.create(self.bot, self.owner(), name)

	async def test_every_change_is_logged_where_it_happens(self) :
		await self.drain()
		with patch.object(Networks, "log_change_by") as log :
			await Networks.create(self.bot, self.owner(), "Shops")
			await Networks.add(self.bot, self.owner(), SHOP)
			Networks.remove(self.bot, self.owner(), SHOP)
			await Networks.add(self.bot, self.owner(), CLUB)
			Networks.delete(self.bot, self.owner())
		self.assertEqual([call.args[0].id for call in log.call_args_list], [HOME, SHOP, HOME, SHOP, HOME, CLUB, HOME, HOME, CLUB])
		self.assertNotIn("Server 180", str([call.args[3] for call in log.call_args_list if call.args[0].id != HOME]))


class TestAnotherOwner(NetworkCase) :
	"""A server that was sold, or handed over."""

	async def test_it_is_taken_out_before_anything_happens_there(self) :
		network = self.network(self.shop, self.club)
		self.sold(self.shop)
		await Networks.home_of(self.bot, network)
		with self.assertRaisesRegex(Networks.Paused, "another owner") :
			await Networks.server_of(self.bot, network, SHOP)
		self.assertEqual(members(network), [HOME, CLUB])
		self.assertIn("Server 280", self.logged(self.home))
		self.assertNotIn("Server", self.logged(self.shop))

	async def test_also_when_only_discord_knows(self) :
		network = self.network(self.shop)
		self.owners[SHOP] = STRANGER
		with self.assertRaises(Networks.Paused) :
			await Networks.server_of(self.bot, network, SHOP)
		self.assertEqual(members(network), [HOME])

	async def test_not_when_discord_does_not_answer(self) :
		network = self.network(self.shop)
		self.bot.fetch_guild.side_effect = http_error(500)
		self.shop.owner_id = None
		with self.assertRaisesRegex(Networks.Paused, "didn't tell me") :
			await Networks.server_of(self.bot, network, SHOP)
		self.assertEqual(members(network), [HOME, SHOP])

	async def test_an_answer_is_used_again_for_a_minute(self) :
		network = self.network(self.shop)
		for _ in range(5) :
			await Networks.server_of(self.bot, network, SHOP)
		self.assertEqual(self.bot.fetch_guild.await_count, 1)
		self.sold(self.shop)
		with self.assertRaises(Networks.Paused) :
			await Networks.server_of(self.bot, network, SHOP)

	async def test_a_home_server_with_another_owner_stops_everything(self) :
		network = self.network(self.shop)
		self.sold(self.home)
		with self.assertRaisesRegex(Networks.Paused, "home server has another owner") :
			await Networks.home_of(self.bot, network)
		self.assertEqual(members(network), [HOME, SHOP])
		new_owner = self.owner()
		self.assertFalse(Networks.may_see_servers(new_owner, network))
		with self.assertRaisesRegex(Refused, "former owner") :
			Networks.remove(self.bot, new_owner, SHOP)
		Networks.delete(self.bot, new_owner)
		self.assertIsNone(NetworkTransactions().get(network.id))

	async def test_the_new_owner_is_not_stuck_with_the_old_network(self) :
		network = self.network(self.shop)
		self.sold(self.shop)
		self.assertIsNone(Networks.network_of(self.shop))
		with self.assertRaisesRegex(Refused, "isn't in a network") :
			Networks.remove(self.bot, self.owner(self.shop), HOME)
		self.premium(HOME, SHOP)
		made = await Networks.create(self.bot, self.owner(self.shop), "Mine")
		self.assertEqual((members(network), members(made)), ([HOME], [SHOP]))


class TestPaused(NetworkCase) :
	"""What stops the network without deleting anything."""

	async def check(self, says: str, change, home_too: bool = False) :
		network = self.network(self.shop)
		change()
		with self.assertRaisesRegex(Networks.Paused, says) :
			await (Networks.home_of(self.bot, network) if home_too else Networks.server_of(self.bot, network, SHOP))
		self.assertEqual(members(network), [HOME, SHOP])

	async def test_no_premium(self) :
		await self.check("no premium", lambda : self.premium(SHOP), True)

	async def test_the_module_is_off_at_home(self) :
		await self.check("Home server: The Networks module is off", lambda : self.switch(False, HOME), True)

	async def test_the_module_is_off_in_one_server(self) :
		await self.check("module is off", lambda : self.switch(False, SHOP))

	async def test_the_bot_left(self) :
		await self.check("isn't in this server", lambda : self.guilds.pop(SHOP))

	async def test_an_outage(self) :
		await self.check("has a problem", lambda : setattr(self.shop, "unavailable", True))


class TestCommands(NetworkCase) :

	def setUp(self) :
		super().setUp()
		self.cog = NetworkCommands(self.bot)

	async def test_create_and_add(self) :
		answer = await self.run_command(self.cog.create, self.interaction(), name="Shops")
		self.assertIn("**Shops**", answer)
		self.switch(False, SHOP)
		answer = await self.run_command(self.cog.add, self.interaction(), server=str(SHOP))
		self.assertIn("Server 280", answer)
		self.assertIn("module is off there", answer)
		for nonsense in ("Server 280", "²", "9" * 19, "9" * 30, "") :
			self.assertIn(Networks.NOT_YOURS, await self.run_command(self.cog.add, self.interaction(), server=nonsense))

	async def test_leave_and_remove(self) :
		network = self.network(self.shop, self.club)
		self.assertIn("This server is no longer", await self.run_command(self.cog.leave, self.interaction(self.shop)))
		self.assertIn("**Server 380** is no longer", await self.run_command(self.cog.remove, self.interaction(), server=str(CLUB)))
		self.assertIn("can't leave", await self.run_command(self.cog.leave, self.interaction()))
		self.assertEqual(members(network), [HOME])

	async def test_delete_asks_first(self) :
		network = self.network(self.shop)
		with patch.object(ConfirmButtons, "send_confirmation", AsyncMock(return_value=False)) as ask :
			await self.run_command(self.cog.delete, self.interaction())
			self.assertIsNotNone(NetworkTransactions().get(network.id))
			ask.return_value = True
			self.assertIn("Deleted", await self.run_command(self.cog.delete, self.interaction()))
		self.assertIsNone(NetworkTransactions().get(network.id))
		self.assertIn("isn't the home", await self.run_command(self.cog.delete, self.interaction()))

	async def test_delete_asks_again_who_the_owner_is(self) :
		network, interaction = self.network(), self.interaction()

		async def sold(*_) :
			self.sold(self.home)
			return True

		with patch.object(ConfirmButtons, "send_confirmation", side_effect=sold) :
			self.assertIn("Only the server owner", await self.run_command(self.cog.delete, interaction))
		self.assertIsNotNone(NetworkTransactions().get(network.id))

	async def test_only_the_owners_servers_are_suggested(self) :
		self.network(self.shop)
		choices = [choice.value for choice in await _servers_to_add(self.interaction(), "")]
		self.assertEqual(choices, [str(CLUB)])
		self.assertEqual([c.value for c in await _linked_servers(self.interaction(), "SERVER")], [str(SHOP)])
		self.guilds.pop(SHOP)
		self.assertEqual([c.value for c in await _linked_servers(self.interaction(), "")], [str(SHOP)], "so it can be removed")
		staff = self.person(self.home, STAFF, permissions=discord.Permissions.all())
		for suggest in (_servers_to_add, _linked_servers) :
			self.assertEqual(await suggest(self.interaction(user=staff), ""), [])

	async def test_info_shows_what_is_wrong(self) :
		self.network(self.shop, self.club)
		self.switch(False, SHOP)
		answer = await self.run_command(self.cog.info, self.interaction())
		self.assertIn("The network works.", answer)
		self.assertIn("Servers (3 of 25)", answer)
		self.assertIn("Server 280: ⚠️ The Networks module is off", answer)
		self.premium()
		self.assertIn("Paused. The home server has no premium", await self.run_command(self.cog.info, self.interaction()))

	async def test_info_keeps_the_other_servers_to_the_owner(self) :
		self.network(self.shop, self.club)
		staff = self.person(self.shop, STAFF, permissions=discord.Permissions.all())
		answer = await self.run_command(self.cog.info, self.interaction(self.shop, staff))
		self.assertIn("one of 3", answer)
		self.assertNotIn("Server 180", answer)
		self.sold(self.shop)
		answer = await self.run_command(self.cog.info, self.interaction(self.shop))
		self.assertIn("isn't in a network", answer)
		self.assertNotIn("Bookshops", answer)

	def test_who_may_look(self) :
		check, = NetworkCommands.info.checks
		self.assertTrue(check(self.interaction()))
		nobody = self.person(self.home)
		self.assertFalse(check(self.interaction(user=nobody)))
		self.assertEqual(StaffScopes.get(StaffScopes.ANNOUNCE).presets, ())

	async def test_the_permission_check(self) :
		self.assertEqual(list(ModuleChecks.networks(self.home)), [])
		self.network(self.shop)
		self.assertEqual([check.status for check in ModuleChecks.networks(self.shop)], [NOT_SET])
		self.premium()
		found, _ = ModuleChecks.networks(self.shop)
		self.assertIn("home server has no premium", found.text)
		self.assertFalse(found.is_issue)


NET, OTHER = f"/networks/{GUILD}", api_helpers.OTHER


class TestNetworkRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("networks_router",)
	CALLS = [
		("GET", NET, None), ("POST", NET, {"name" : "Shops"}), ("DELETE", NET, None),
		("POST", f"{NET}/servers", {"server_id" : str(OTHER)}), ("DELETE", f"{NET}/servers/{OTHER}", None),
		("PUT", f"{NET}/verified", {"role_id" : str(ROLE)}), ("PUT", f"{NET}/channel", {"channel_id" : str(TEXT)}),
		("POST", f"{NET}/pairs", {"home_role_id" : str(ROLE), "server_id" : str(OTHER), "role_id" : str(OTHER_ROLE)}),
		("DELETE", f"{NET}/pairs/1", None)]
	FOREIGN = [
		("DELETE", f"{NET}/servers/{OTHER}", None), ("PUT", f"{NET}/verified", {"role_id" : str(OTHER_ROLE)}),
		("PUT", f"{NET}/channel", {"channel_id" : str(OTHER_TEXT)}),
		("POST", f"{NET}/pairs", {"home_role_id" : str(OTHER_ROLE), "server_id" : str(OTHER), "role_id" : str(OTHER_ROLE)}),
		("DELETE", f"{NET}/pairs/1", None)]

	def setUp(self) :
		super().setUp()
		Networks.reset()
		self.app.state.bot.fetch_guild = AsyncMock(side_effect=lambda i, **_ : SimpleNamespace(
			owner_id=(self.guild if i == GUILD else self.other).owner_id))

	def make_foreign(self) :
		self.ok("POST", NET, {"name" : "Mine"})
		self.ok("POST", f"/networks/{OTHER}", {"name" : "Theirs"})

	def foreign_state(self) :
		return self.ok("GET", f"/networks/{OTHER}")

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_from_start_to_end(self) :
		self.assertEqual(self.ok("GET", NET), {"network" : None, "verified" : {"role_id" : None, "problem" : None},
		                                       "announcements" : {"channel_id" : None, "problem" : None},
		                                       "limits"  : {"servers" : 25, "name" : 100, "pairs" : 25}})
		made = self.ok("POST", NET, {"name" : "Shops"})["network"]
		self.assertEqual((made["name"], made["is_home"], made["paused"], made["server_count"]), ("Shops", True, None, 1))
		added = self.ok("POST", f"{NET}/servers", {"server_id" : str(OTHER)})["network"]["servers"][1]
		self.assertEqual(added, {"server_id" : str(OTHER), "name" : f"Server {OTHER}", "is_home" : False, "problem" : None})
		self.refused("DELETE", f"{NET}/servers/{GUILD}", says="can't leave")
		self.assertIsNone(self.ok("DELETE", f"/networks/{OTHER}/servers/{OTHER}")["network"])
		self.assertIn("Shops", self.ok("DELETE", NET)["message"])

	def test_only_the_owner_changes_it(self) :
		for method, path, body in self.CALLS[1 :] :
			if path.endswith("/channel") :  # for staff too
				continue
			self.refused(method, path, body, user=api_helpers.STAFF, status=403, says="Only the server owner")

	def test_a_server_of_someone_else(self) :
		self.ok("POST", NET, {"name" : "Shops"})
		self.other.owner_id = api_helpers.STAFF
		theirs = self.refused("POST", f"{NET}/servers", {"server_id" : str(OTHER)}, says="couldn't find")
		self.assertEqual(self.refused("POST", f"{NET}/servers", {"server_id" : "555"}), theirs)

	def test_staff_elsewhere_do_not_see_the_other_servers(self) :
		self.ok("POST", NET, {"name" : "Shops"})
		self.ok("POST", f"{NET}/servers", {"server_id" : str(OTHER)})
		self.assertEqual(len(self.ok("GET", NET, user=api_helpers.STAFF)["network"]["servers"]), 2)
		seen = self.ok("GET", f"/networks/{OTHER}", user=api_helpers.STAFF)
		self.assertEqual([server["server_id"] for server in seen["network"]["servers"]], [str(OTHER)])
		self.assertNotIn(str(GUILD), str(seen))


class TestRemoval(NetworkCase) :
	"""/gdpr removal of the owner."""

	def test_a_network_of_a_server_the_bot_left_goes(self) :
		network = self.network(self.shop)
		self.assertTrue(Registry._sources["Server networks"].export(OWNER)[0].kept)
		Registry._sources["Server networks"].erase(OWNER)
		self.assertEqual(NetworkTransactions().get(network.id).owner_id, OWNER, "it works because the bot knows the owner")
		self.assertEqual([record.kept for record in Registry._sources["Server networks"].export(OWNER)], [True])
		ServerTransactions().delete_soft(HOME)
		Registry._sources["Server networks"].erase(OWNER)
		self.assertIsNone(NetworkTransactions().get(network.id))
		self.assertEqual(Registry._sources["Server networks"].export(OWNER), [])


if __name__ == "__main__" :
	unittest.main()
