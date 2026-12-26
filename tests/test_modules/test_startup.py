"""Tests for sharding and the once-per-start command sync (classes/kernel/startup.py, main.py).

main.py can't be imported in a test (it builds the database and starts the bot), so its wiring is checked by
reading its syntax tree.
"""
import ast
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from classes.kernel import startup
from classes.support.devroom import notify_dev

MAIN = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "main.py")


class TestShardCount(unittest.TestCase) :

	def test_five_shards_one_while_debugging(self) :
		self.assertEqual(startup.shard_count("FALSE"), 5)
		self.assertEqual(startup.shard_count("TRUE"), 1)
		self.assertEqual(startup.shard_count(" true "), 1)
		self.assertEqual(startup.shard_count(""), 5)

	def test_reads_debug_from_the_environment(self) :
		with patch.dict(os.environ, {"DEBUG" : "TRUE"}) :
			self.assertEqual(startup.shard_count(), 1)
		with patch.dict(os.environ, {}, clear=True) :
			self.assertEqual(startup.shard_count(), 5)


class TestFirstReady(unittest.TestCase) :

	def test_true_once_per_process(self) :
		with patch.object(startup, "_started", False) :
			self.assertTrue(startup.first_ready())
			self.assertFalse(startup.first_ready(), "a reconnect must not repeat start-up work")
			self.assertFalse(startup.first_ready())


class TestMainWiring(unittest.TestCase) :

	@classmethod
	def setUpClass(cls) :
		with open(MAIN, encoding="utf-8") as file :
			cls.tree = ast.parse(file.read())

	def test_bot_is_auto_sharded(self) :
		calls = [ast.unparse(node.func) for node in ast.walk(self.tree) if isinstance(node, ast.Call)]
		self.assertIn("commands.AutoShardedBot", calls)
		self.assertNotIn("commands.Bot", calls)

	def test_commands_sync_once_through_the_queue(self) :
		on_ready = next(node for node in ast.walk(self.tree)
		                if isinstance(node, ast.AsyncFunctionDef) and node.name == "on_ready")
		syncs = [node for node in ast.walk(self.tree)
		         if isinstance(node, ast.Call) and ast.unparse(node.func) == "bot.tree.sync"]
		self.assertEqual(len(syncs), 1, "one sync, in on_ready")
		source = ast.unparse(on_ready)
		self.assertIn("Queue().add(bot.tree.sync(), priority=2)", source)
		self.assertNotIn("await bot.tree.sync()", source)
		self.assertLess(source.index("first_ready()"), source.index("bot.tree.sync()"),
		                "the guard comes before the sync")


class TestStartupNotice(unittest.IsolatedAsyncioTestCase) :
	"""on_ready sends this notice before it syncs the commands, so it must never raise."""

	async def send(self, environment: dict[str, str], bot: MagicMock) -> None :
		with open(MAIN, encoding="utf-8") as file :
			tree = ast.parse(file.read())
		tree.body = [node for node in tree.body if getattr(node, "name", "") == "send_startup_notification"]
		names = {"bot" : bot, "notify_dev" : notify_dev, "BOT_NAME" : "Community Weaver", "VERSION" : "1"}
		exec(compile(tree, MAIN, "exec"), names)
		with patch.dict(os.environ, environment), patch("classes.support.devroom.logging") :
			if not environment :
				os.environ.pop("DEVCHANNEL", None)
			await names["send_startup_notification"]()

	async def test_without_a_usable_dev_channel(self) :
		for environment in ({}, {"DEVCHANNEL" : ""}, {"DEVCHANNEL" : "status"}) :
			with self.subTest(environment) :
				bot = MagicMock(guilds=[])
				await self.send(environment, bot)
				bot.get_channel.assert_not_called()

	async def test_goes_to_the_dev_channel_and_survives_a_failure(self) :
		for error in (None, RuntimeError("Missing Access")) :
			with self.subTest(error) :
				bot = MagicMock(guilds=[1, 2])
				bot.get_channel.return_value.send = AsyncMock(side_effect=error)
				await self.send({"DEVCHANNEL" : "123"}, bot)
				bot.get_channel.assert_called_once_with(123)
				bot.get_channel.return_value.send.assert_awaited_once_with(
					"Community Weaver version 1 is in 2 servers and has started up successfully!")


if __name__ == "__main__" :
	unittest.main()
