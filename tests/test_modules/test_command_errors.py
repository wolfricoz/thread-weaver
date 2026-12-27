"""Tests for what people see when a command fails (modules/logs.py): a private answer, without the error's own text."""
import asyncio
import traceback
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.AccessControl import PremiumOnly
from database.database import SessionLocal, create_bot_database, drop_bot_database
from modules.logs import Logging


def run(coroutine) :
	return asyncio.run(coroutine)


class TestCommandErrors(unittest.TestCase) :

	def setUp(self) :
		self.cog = Logging(SimpleNamespace())
		channel = SimpleNamespace(send=AsyncMock())
		self.interaction = SimpleNamespace(
			response=SimpleNamespace(is_done=MagicMock(return_value=False), send_message=AsyncMock()),
			followup=SimpleNamespace(send=AsyncMock()), channel=channel, data={}, command=SimpleNamespace(name="warn"),
			user=SimpleNamespace(id=5), guild=SimpleNamespace(id=1, name="Server", text_channels=[channel],
			                                                  owner=SimpleNamespace(send=AsyncMock())))

	def failing(self, error) :
		with patch("modules.logs.notify_audit", AsyncMock()), patch.object(Logging, "_capture", return_value="ref1") :
			run(self.cog.on_app_command_error(self.interaction, error))
		self.interaction.channel.send.assert_not_awaited()
		self.interaction.guild.owner.send.assert_not_awaited()

	def test_a_refusal_is_private(self) :
		self.failing(app_commands.CheckFailure())
		self.interaction.response.send_message.assert_awaited_once_with("You do not have permission.", ephemeral=True)

	def test_a_premium_command_is_refused_once(self) :
		self.failing(PremiumOnly("Only for premium servers."))
		self.interaction.response.send_message.assert_awaited_once()
		sent = self.interaction.response.send_message.await_args
		self.assertEqual((sent.args, sent.kwargs["ephemeral"]), (("Only for premium servers.",), True))
		self.interaction.followup.send.assert_not_awaited()

	def test_after_a_defer_it_is_still_private(self) :
		self.interaction.response.is_done.return_value = True
		self.failing(app_commands.CheckFailure())
		self.interaction.followup.send.assert_awaited_once_with("You do not have permission.", ephemeral=True)

	def test_an_unexpected_error_isnt_quoted(self) :
		self.failing(app_commands.AppCommandError("the member's secret"))
		sent = self.interaction.response.send_message.await_args.args[0]
		self.assertNotIn("secret", sent)
		self.assertIn("ref1", sent)

	def test_an_expired_command_posts_nothing_elsewhere(self) :
		self.interaction.response.send_message.side_effect = discord.NotFound(MagicMock(status=404, reason=""), "expired")
		self.failing(app_commands.CheckFailure())

	def test_database_errors_dont_quote_values(self) :
		queries = {
			"SELECT nothing WHERE :value = ''"                    : "column",  # quotes the query
			"INSERT INTO servers (id, name) VALUES (NULL, :value)" : "null value",  # quotes the row
		}
		create_bot_database()
		self.addCleanup(drop_bot_database)
		for query, expected in queries.items() :
			with self.subTest(query), SessionLocal() as session :
				with self.assertRaises(SQLAlchemyError) as failed :
					session.execute(text(query), {"value" : "a secret"})
				printed = "".join(traceback.format_exception(failed.exception))
				self.assertIn(expected, printed)
				self.assertNotIn("a secret", printed.replace('"a secret"', ""))  # this test's own line


if __name__ == "__main__" :
	unittest.main()
