"""Test for /forum add_all: the forums are stored under the server, not under the user who ran the command."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cog runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum.AutoMod import AutoMod  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules.Forums import Forums  # noqa: E402

GUILD, USER = 601, 602


class TestAddAll(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()

	def tearDown(self) :
		drop_bot_database()
		AutoMod().clear_cache()

	async def test_forums_are_stored_under_the_server(self) :
		channels = [
			SimpleNamespace(id=6010, name="help", type=discord.ChannelType.forum),
			SimpleNamespace(id=6011, name="ideas", type=discord.ChannelType.forum),
			SimpleNamespace(id=6012, name="general", type=discord.ChannelType.text),
		]
		interaction = SimpleNamespace(guild=SimpleNamespace(id=GUILD, name="Server", channels=channels),
		                              user=SimpleNamespace(id=USER),
		                              response=SimpleNamespace(send_message=AsyncMock()))

		self.assertEqual([], AutoMod().fetch_cache(GUILD))
		await Forums.add_all.callback(None, interaction)

		self.assertEqual({6010, 6011}, set(ForumTransactions().get_all(GUILD, id_only=True)))
		self.assertFalse(ServerTransactions().exists(USER), "the user's id must not become a server")
		self.assertEqual({6010, 6011}, set(AutoMod().fetch_cache(GUILD)), "automod must see the new forums right away")


if __name__ == "__main__" :
	unittest.main()
