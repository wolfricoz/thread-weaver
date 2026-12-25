"""Tests for the welcome message in a server the bot has just joined (classes/support/Onboarding.py, overhaul item 11-4)."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database

# The view reads the support server.
create_bot_database()

from classes.support import Onboarding  # noqa: E402
from listeners.ServerJoins import ServerJoins  # noqa: E402
from views.v2.OnboardingLayout import OnboardingLayout  # noqa: E402

FORBIDDEN = discord.Forbidden(MagicMock(status=403), "Missing Access")


def text_channel(channel_id: int, can_write: bool) -> MagicMock :
	channel = MagicMock(spec=discord.TextChannel, id=channel_id)
	channel.permissions_for = lambda who : discord.Permissions(view_channel=True, send_messages=can_write)
	return channel


def server(*channels, owner=True) -> SimpleNamespace :
	person = SimpleNamespace(send=AsyncMock())
	guild = SimpleNamespace(id=1, name="Test_", me=SimpleNamespace(id=99), text_channels=list(channels), owner_id=7,
	                        owner=person if owner else None, fetch_member=AsyncMock(return_value=person), person=person)
	for channel in channels :
		channel.guild = guild
	return guild


class TestWelcome(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()

	def test_it_goes_to_the_first_channel_where_the_bot_can_write(self) :
		closed, first, second = text_channel(1, False), text_channel(2, True), text_channel(3, True)
		guild = server(closed, first, second)
		self.assertTrue(asyncio.run(Onboarding.deliver(guild)))
		self.assertIsInstance(first.send.await_args.kwargs["view"], OnboardingLayout)
		for other in (closed.send, second.send, guild.person.send) :
			other.assert_not_awaited()

	def test_without_a_channel_the_owner_hears_why(self) :
		failing = text_channel(2, True)
		failing.send.side_effect = FORBIDDEN
		for guild in (server(), server(text_channel(1, False)), server(failing), server(owner=False)) :
			self.assertTrue(asyncio.run(Onboarding.deliver(guild)))
			text = guild.person.send.await_args.args[0]
			self.assertIn("**Test\\_**", text)
			self.assertIn("Send Messages", text)
			self.assertIn("/setup", text)

	def test_an_owner_without_dms_is_no_error(self) :
		guild = server()
		guild.person.send.side_effect = FORBIDDEN
		self.assertFalse(asyncio.run(Onboarding.deliver(guild)))

	def test_joining_a_server_queues_it_once(self) :
		guild = server()
		with patch("listeners.ServerJoins.ServerPresence") as presence, patch.object(Onboarding, "Queue") as queue, \
				patch.object(Onboarding, "deliver", new=MagicMock(return_value="task")) as deliver :
			asyncio.run(ServerJoins(MagicMock()).on_guild_join(guild))
		presence.restore.assert_called_once_with(1)
		deliver.assert_called_once_with(guild)
		queue.return_value.add.assert_called_once_with("task")


if __name__ == "__main__" :
	unittest.main()
