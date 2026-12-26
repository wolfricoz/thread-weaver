"""Tests for the beta switch (AccessControl, Modules and /dev beta, overhaul item 99-6).

On the beta bot (BETA_BOT=TRUE) modules only work on servers that a developer added. On any other bot nothing changes.
"""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from database.database import create_bot_database, drop_bot_database

# Importing the cog runs AccessControl(), which reads the staff table.
create_bot_database()

import discord  # noqa: E402
from discord.app_commands import Choice  # noqa: E402

from classes.automation.common import Refused  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.kernel.AccessControl import AccessControl, is_beta_bot  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Modules import FORUMS, ModuleDisabled  # noqa: E402
from classes.setup import Setup  # noqa: E402
from database.transactions.BetaTransactions import BetaTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from modules.Dev import NO_BETA_BOT, Dev  # noqa: E402
from modules.Modules import ModuleSwitch  # noqa: E402
from views.setup.SetupLayout import open_setup  # noqa: E402

IN, OUT, UNKNOWN, DEV = 501, 502, 503, 7


class BetaCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		cache = patch.dict(ConfigData().data, clear=True)
		cache.start()
		self.addCleanup(cache.stop)
		for guild_id in (IN, OUT) :
			ServerTransactions().add(guild_id, "owner", f"Server {guild_id}", 10, None)
			Modules.set_enabled(guild_id, FORUMS, True)
		self.addCleanup(setattr, AccessControl(), "beta", [])

	def beta_bot(self, value="TRUE") :
		patcher = patch.dict(os.environ, {"BETA_BOT" : value})
		patcher.start()
		self.addCleanup(patcher.stop)
		AccessControl().reload_beta()


class TestBetaSwitch(BetaCase) :

	def test_only_true_makes_it_the_beta_bot(self) :
		with patch.dict(os.environ) :
			os.environ.pop("BETA_BOT", None)
			self.assertFalse(is_beta_bot())
		for value, expected in (("TRUE", True), ("true ", True), ("FALSE", False), ("", False), ("1", False)) :
			with patch.dict(os.environ, {"BETA_BOT" : value}) :
				self.assertEqual(is_beta_bot(), expected, value)

	def test_the_flag_changes_nothing_on_the_live_bot(self) :
		BetaTransactions().add(IN)
		self.beta_bot("FALSE")
		self.assertEqual(AccessControl().beta, [])
		for guild_id in (IN, OUT) :
			self.assertFalse(AccessControl().outside_beta(guild_id))
			self.assertTrue(Modules.is_enabled(guild_id, FORUMS))

	def test_on_the_beta_bot_modules_only_work_in_the_beta(self) :
		BetaTransactions().add(IN)
		self.beta_bot()
		self.assertTrue(Modules.is_enabled(IN, FORUMS))
		self.assertFalse(Modules.is_enabled(OUT, FORUMS))
		self.assertTrue(Modules.is_enabled(OUT, "CORE"))
		self.assertTrue(Modules.is_enabled(None, FORUMS))
		self.assertFalse(Modules.is_enabled(IN, Modules.SAFETY), "the beta doesn't switch modules on")

	def test_the_list_only_holds_known_servers_and_goes_with_them(self) :
		self.assertFalse(BetaTransactions().add(UNKNOWN))
		self.assertTrue(BetaTransactions().add(IN))
		self.assertTrue(BetaTransactions().add(IN), "adding it again is fine")
		self.assertEqual(BetaTransactions().ids(), [IN])
		ServerTransactions().delete_permanent(IN)
		self.assertEqual(BetaTransactions().ids(), [])

	def test_a_command_outside_the_beta_says_why(self) :
		self.beta_bot()
		cog = Modules.ModuleCog()
		cog.module = FORUMS
		with self.assertRaises(ModuleDisabled) as error :
			asyncio.run(cog.interaction_check(SimpleNamespace(guild=SimpleNamespace(id=OUT))))
		self.assertEqual(str(error.exception), Modules.NOT_IN_BETA)

	def test_modules_switch_refuses_outside_the_beta(self) :
		self.beta_bot()
		interaction = SimpleNamespace(guild=SimpleNamespace(id=OUT), user=SimpleNamespace(id=DEV, mention="<@7>"))
		with patch("modules.Modules.send_response", new=AsyncMock()) as answer, patch("modules.Modules.Queue") :
			asyncio.run(ModuleSwitch.switch.callback(ModuleSwitch(MagicMock()), interaction, Choice(name="Safety", value="SAFETY"),
			                                         Choice(name="on", value="on")))
		self.assertIn(Modules.NOT_IN_BETA, answer.await_args.args[1])
		with patch.dict(os.environ, {"BETA_BOT" : "FALSE"}) :
			self.assertFalse(Modules.is_enabled(OUT, Modules.SAFETY))


class TestBetaCommands(BetaCase) :

	def run_command(self, command, *args) -> str :
		bot = MagicMock()
		bot.get_guild = lambda guild_id : SimpleNamespace(id=guild_id, name="Test_") if guild_id in (IN, OUT, UNKNOWN) else None
		with patch("modules.Dev.send_response", new=AsyncMock()) as answer :
			asyncio.run(command.callback(Dev(bot), SimpleNamespace(user=SimpleNamespace(id=DEV)), *args))
		self.assertTrue(answer.await_args.kwargs["ephemeral"])
		return answer.await_args.args[1]

	def test_add_list_and_remove_work_at_once(self) :
		self.beta_bot()
		self.assertIn("No server", self.run_command(Dev.beta_list))
		self.assertIn("is in the beta", self.run_command(Dev.beta_add, f" {IN} "))
		self.assertTrue(Modules.is_enabled(IN, FORUMS))
		self.assertIn(f"Test\\_ (`{IN}`)", self.run_command(Dev.beta_list))
		self.assertIn("out of the beta", self.run_command(Dev.beta_remove, str(IN)))
		self.assertFalse(Modules.is_enabled(IN, FORUMS))
		self.assertIn("isn't in the beta", self.run_command(Dev.beta_remove, str(IN)))

	def test_setup_says_so_instead_of_starting(self) :
		boss = lambda guild_id : SimpleNamespace(guild=SimpleNamespace(id=guild_id),
		                                         guild_permissions=discord.Permissions(manage_guild=True))
		self.beta_bot()
		BetaTransactions().add(IN)
		AccessControl().reload_beta()
		answer = AsyncMock()
		asyncio.run(open_setup(SimpleNamespace(guild=SimpleNamespace(id=OUT), user=boss(OUT),
		                                       response=SimpleNamespace(send_message=answer))))
		self.assertIn(Modules.NOT_IN_BETA, answer.await_args.args[0])
		with self.assertRaisesRegex(Refused, "beta") :
			Setup.switch_on(boss(OUT), [FORUMS])
		self.assertEqual(Setup.switch_on(boss(IN), [FORUMS]), [])  # it was on already

	def test_what_cannot_be_added(self) :
		self.beta_bot()
		for server, why in (("nope", "not in a server"), ("999", "not in a server"), (str(UNKNOWN), "don't know this server")) :
			self.assertIn(why, self.run_command(Dev.beta_add, server))
		self.assertEqual(BetaTransactions().ids(), [])

	def test_on_the_live_bot_they_only_say_so(self) :
		self.beta_bot("FALSE")
		for command, args in ((Dev.beta_add, (str(IN),)), (Dev.beta_remove, (str(IN),)), (Dev.beta_list, ())) :
			self.assertEqual(self.run_command(command, *args), NO_BETA_BOT)
		self.assertEqual(BetaTransactions().ids(), [])

	def test_they_are_for_developers(self) :
		with patch.object(AccessControl(), "staff", {"dev" : [DEV], "rep" : [8]}) :
			for command in Dev.beta.commands :
				check, = command.checks
				self.assertTrue(check(SimpleNamespace(user=SimpleNamespace(id=DEV))))
				self.assertFalse(check(SimpleNamespace(user=SimpleNamespace(id=8))), command.name)


if __name__ == "__main__" :
	unittest.main()
