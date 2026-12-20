"""Baseline tests for premium checks: ServerTransactions.get_premium_ids and AccessControl.is_premium.

Premium gates the forum pattern checks today and many new features later (section 11), so these pin which
servers count as premium. Runs against the test database.
"""
import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from classes.kernel.AccessControl import AccessControl
from database.database import create_bot_database, drop_bot_database
from database.transactions.ServerTransactions import ServerTransactions

ACTIVE = 101
EXPIRED = 102
NEVER = 103
LEFT = 104


class TestPremium(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		servers = ServerTransactions()
		for guild_id in (ACTIVE, EXPIRED, NEVER, LEFT) :
			servers.add(guild_id, "owner", f"Server {guild_id}", 10, None)
		servers.update(ACTIVE, premium=datetime.now() + timedelta(days=30))
		servers.update(EXPIRED, premium=datetime.now() - timedelta(days=1))
		servers.update(LEFT, premium=datetime.now() + timedelta(days=30))
		servers.delete_soft(LEFT)
		AccessControl().reload()

	def tearDown(self) :
		drop_bot_database()
		AccessControl().premium = []

	def test_only_unexpired_servers_still_present_are_premium(self) :
		self.assertEqual(ServerTransactions().get_premium_ids(), [ACTIVE])

	def test_is_premium(self) :
		access = AccessControl()
		self.assertTrue(access.is_premium(ACTIVE))
		for guild_id in (EXPIRED, NEVER, LEFT) :
			with self.subTest(guild_id=guild_id) :
				self.assertFalse(access.is_premium(guild_id))

	def test_premium_is_cached_until_reload(self) :
		ServerTransactions().update(NEVER, premium=datetime.now() + timedelta(days=30))
		self.assertFalse(AccessControl().is_premium(NEVER))
		AccessControl().reload_premium()
		self.assertTrue(AccessControl().is_premium(NEVER))

	def test_premium_command_check(self) :
		check = AccessControl().check_premium()

		def interaction(guild_id) :
			return SimpleNamespace(guild=SimpleNamespace(id=guild_id),
			                       response=SimpleNamespace(send_message=AsyncMock()))

		predicate = check(lambda : None).__discord_app_commands_checks__[0]
		allowed = interaction(ACTIVE)
		self.assertTrue(asyncio.run(predicate(allowed)))
		allowed.response.send_message.assert_not_called()

		refused = interaction(NEVER)
		self.assertFalse(asyncio.run(predicate(refused)))
		refused.response.send_message.assert_awaited_once_with("This command is premium only", ephemeral=True)


if __name__ == "__main__" :
	unittest.main()
