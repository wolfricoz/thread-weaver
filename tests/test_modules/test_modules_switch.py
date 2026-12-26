"""Tests for per-server module switches (classes/kernel/Modules.py, modules/Modules.py, overhaul item 01-10).

A switched-off module's commands refuse with a message, its listeners and tasks do nothing for that server, and
a new server (no keys) has only the core on. Discord and the database are stubbed; settings come from
ConfigData's cache.
"""
import ast
import asyncio
import glob
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice

from database.database import create_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.kernel import Modules  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Modules import FORUMS, ModuleCog, ModuleDisabled  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ON, OFF = 111, 222  # a server with the forum module on, and a new server with no keys


def run(coro) :
	return asyncio.run(coro)


class ModuleTestCase(unittest.TestCase) :

	def setUp(self) :
		config = ConfigData()
		self.cache = patch.dict(config.data, {str(ON) : {Modules.get(FORUMS).key : "ENABLED"}, str(OFF) : {}})
		self.cache.start()
		self.no_db = patch.object(config, "load_guild", side_effect=lambda gid : config.data.setdefault(str(gid), {}))
		self.no_db.start()

	def tearDown(self) :
		self.no_db.stop()
		self.cache.stop()


class TestRegistry(unittest.TestCase) :

	def test_every_switch_key_is_a_config_key(self) :
		for module in Modules.switchable() :
			self.assertIn(module.key, set(ConfigMapping), module.name)

	def test_covered_cogs_exist(self) :
		classes = set()
		for path in glob.glob(os.path.join(ROOT, "modules", "*.py")) + glob.glob(os.path.join(ROOT, "listeners", "*.py")) \
				+ glob.glob(os.path.join(ROOT, "tasks", "*.py")) :
			with open(path, encoding="utf-8") as file :
				classes |= {node.name for node in ast.walk(ast.parse(file.read())) if isinstance(node, ast.ClassDef)}
		for module in Modules.REGISTRY.values() :
			for name in module.covers :
				self.assertIn(name, classes, f"{module.name} covers {name}")

	def test_forums_is_the_first_module(self) :
		self.assertEqual(Modules.switchable()[0].name, FORUMS)


class TestState(ModuleTestCase) :

	def test_new_server_has_only_core_on(self) :
		self.assertTrue(Modules.is_enabled(OFF, "CORE"))
		self.assertFalse(Modules.is_enabled(OFF, FORUMS))

	def test_switched_on(self) :
		self.assertTrue(Modules.is_enabled(ON, FORUMS))

	def test_any_on_off_spelling(self) :
		ConfigData().data[str(OFF)][Modules.get(FORUMS).key] = "on"
		self.assertTrue(Modules.is_enabled(OFF, FORUMS))
		ConfigData().data[str(OFF)][Modules.get(FORUMS).key] = "DISABLED"
		self.assertFalse(Modules.is_enabled(OFF, FORUMS))

	def test_nothing_is_gated_outside_a_server(self) :
		self.assertTrue(Modules.is_enabled(None, FORUMS))

	def test_set_enabled_writes_the_config_key(self) :
		with patch.object(Modules, "ConfigTransactions") as transactions :
			Modules.set_enabled(OFF, FORUMS, True)
			Modules.set_enabled(OFF, "forums", False)
		write = transactions.return_value.toggle_add
		self.assertEqual([c.args for c in write.call_args_list],
		                 [(OFF, "MODULE_FORUMS", "ENABLED"), (OFF, "MODULE_FORUMS", "DISABLED")])

	def test_core_cannot_be_switched(self) :
		with self.assertRaises(ValueError) :
			Modules.set_enabled(OFF, "CORE", False)


class TestCommands(ModuleTestCase) :

	@classmethod
	def setUpClass(cls) :
		create_bot_database()  # these import cogs, and another module may have dropped the tables since the import above

	def interaction(self, guild_id) :
		return SimpleNamespace(guild=SimpleNamespace(id=guild_id), user=SimpleNamespace(id=1))

	def test_forum_cogs_belong_to_the_module(self) :
		from modules.CleanUp import CleanUp
		from modules.Forums import Forums
		for cog in (Forums, CleanUp) :
			self.assertTrue(issubclass(cog, ModuleCog), cog.__name__)
			self.assertEqual(cog.module, FORUMS)

	def test_command_refuses_while_off(self) :
		from modules.Forums import Forums
		cog = Forums(bot=None)
		command = next(c for c in cog.walk_app_commands() if c.name == "add")
		with self.assertRaises(ModuleDisabled) as refused :
			run(command._check_can_run(self.interaction(OFF)))
		self.assertIn("**Forums** module is off on this server", str(refused.exception))
		self.assertIn("/modules switch", str(refused.exception))

	def test_command_runs_while_on(self) :
		from modules.Forums import Forums
		cog = Forums(bot=None)
		self.assertTrue(run(cog.interaction_check(self.interaction(ON))))

	def test_error_handler_shows_the_message(self) :
		from modules.logs import Logging
		cog = Logging.__new__(Logging)
		error = ModuleDisabled(Modules.get(FORUMS))
		interaction = SimpleNamespace(namespace=SimpleNamespace(), data={}, command=None)
		with patch.object(Logging, "on_fail_message", AsyncMock()) as fail, \
				patch.object(Logging, "_format_options", return_value="") :
			run(cog.on_app_command_error(interaction, error))
		fail.assert_awaited_once()
		self.assertEqual(fail.await_args.args[1], str(error), "not the generic 'You do not have permission.'")


class TestListenersAndTasks(ModuleTestCase) :

	def message(self, guild_id) :
		thread = MagicMock(spec=discord.Thread)
		thread.id = 5
		thread.parent = MagicMock(spec=discord.ForumChannel)
		return SimpleNamespace(guild=SimpleNamespace(id=guild_id), channel=thread, id=6)

	def test_automod_listener_does_nothing_while_off(self) :
		from classes.automod.Engine import Verdict
		from listeners import ThreadAutoMod as listener
		cog = listener.ThreadAutoMod(bot=None)
		check = AsyncMock(return_value=Verdict(removed=True))
		post = lambda guild_id : SimpleNamespace(**vars(self.message(guild_id)) | {"id" : 5}, author=SimpleNamespace(id=3))
		with patch.object(listener.Engine, "check", check), \
				patch.object(listener.ConfigData, "is_ignored", return_value=False) :
			run(cog.on_message(post(OFF)))
			run(cog.on_message_edit(None, post(OFF)))
			check.assert_not_awaited()
			run(cog.on_message(post(ON)))
			check.assert_awaited_once()

	def test_thread_ping_does_nothing_while_off(self) :
		from listeners import ThreadAutoMod as listener
		cog = listener.ThreadAutoMod(bot=None)
		thread = SimpleNamespace(type=discord.ChannelType.public_thread, guild=SimpleNamespace(id=OFF))
		# The module check comes first, so the listener never gets as far as the ignore list.
		with patch.object(listener.ConfigData, "is_ignored", return_value=False) as ignored :
			run(cog.on_thread_create(thread))
		ignored.assert_not_called()

	def test_forum_task_skips_servers_with_the_module_off(self) :
		from tasks import ForumTask as task_module
		cog = task_module.ForumTask.__new__(task_module.ForumTask)
		cog.bot = SimpleNamespace(guilds=[SimpleNamespace(id=OFF), SimpleNamespace(id=ON)])
		with patch.object(task_module, "ForumTransactions") as forums, patch.object(task_module, "KeepAlive") as keep_alive, \
				patch.object(task_module, "DeletedPosts") :
			forums.return_value.get_all.return_value = []
			run(cog.check_forums_task.coro(cog))
		self.assertEqual([c.args for c in forums.return_value.get_all.call_args_list], [(ON,)])
		self.assertEqual([c.args[1].id for c in keep_alive.queue_sweep.call_args_list], [ON])


class TestModulesCommand(ModuleTestCase) :

	def setUp(self) :
		super().setUp()
		from modules import Modules as command_module
		self.command_module = command_module
		self.cog = command_module.ModuleSwitch(bot=None)
		self.replies = []
		self.reply = patch.object(command_module, "send_response",
		                          AsyncMock(side_effect=lambda i, text, **kw : self.replies.append(text)))
		self.reply.start()

	def tearDown(self) :
		self.reply.stop()
		super().tearDown()

	def interaction(self, guild_id) :
		return SimpleNamespace(guild=SimpleNamespace(id=guild_id), user=SimpleNamespace(mention="@staff"))

	def test_list_shows_each_module_state(self) :
		run(self.cog.list_modules.callback(self.cog, self.interaction(OFF)))
		self.assertIn("**Core** (always on)", self.replies[0])
		self.assertIn("**Forums** (off)", self.replies[0])

	def test_switch_saves_logs_and_answers(self) :
		with patch.object(self.command_module.Modules, "set_enabled") as saved, \
				patch.object(self.command_module, "Queue") as queue :
			run(self.cog.switch.callback(self.cog, self.interaction(OFF), Choice(name="Forums", value=FORUMS),
			                             Choice(name="on", value="on")))
		saved.assert_called_once_with(OFF, FORUMS, True)
		queue.return_value.add.assert_called_once()
		queue.return_value.add.call_args.args[0].close()
		self.assertEqual(self.replies, ["The **Forums** module is now on in this server."])

	def test_core_is_not_offered(self) :
		choices = self.cog.switch._params["module"].choices
		self.assertEqual([c.value for c in choices], [m.name for m in Modules.switchable()])
		self.assertNotIn("CORE", [c.value for c in choices])


if __name__ == "__main__" :
	unittest.main()
