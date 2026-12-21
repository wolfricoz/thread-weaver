"""Tests for the log of setting changes (classes/kernel/config/utils.py, overhaul item 04-6).

Changes still reach CHANGES_LOG on servers that set that up before the Logging module existed, and follow the
module's routing elsewhere. Uses the router tests' server and channels.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from discord.app_commands import Choice

from classes.discordcontrollers.forum.AutoMod import send_layout
from classes.kernel.ConfigData import ConfigData
from classes.kernel.config.utils import ConfigUtils
from classes.logging.LogRouter import LogRouter
from classes.logging.entries import setting_change
from modules.Config import Config
from modules.Logging import ServerLogs
from modules.Modules import ModuleSwitch
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_log_router as base

CHANGE = {"CLEANUP_ENABLED" : "ENABLED"}


class TestSettingLog(base.LogTestCase) :

	async def change(self, changes=None) -> None :
		await ConfigUtils.log_change(self.guild, changes or CHANGE, user_name="<@1>")
		await self.drain()

	async def test_an_existing_setup_keeps_its_log_without_the_module(self) :
		self.set(ConfigMapping.CHANGE_LOG_CHANNEL, base.OWN)
		self.set(ConfigMapping.LOG_CHANGES, "ENABLED")
		await self.change()
		text, = self.sent(base.OWN)
		self.assertTrue(text.startswith("[CONFIG CHANGE] <@1> changed the configuration:\n- `CLEANUP_ENABLED`: ENABLED"))
		allowed = self.channels[base.OWN].send.call_args.kwargs["allowed_mentions"]
		self.assertEqual(allowed.to_dict(), discord.AllowedMentions.none().to_dict())
		self.switch()
		await self.change()
		self.assertEqual(len(self.sent(base.OWN)), 2, "and with it")
		self.switch(False)
		await self.change()
		self.assertEqual(len(self.sent(base.OWN)), 2, "but not once staff switch it off")

	async def test_a_channel_without_the_toggle_stays_quiet(self) :
		self.set(ConfigMapping.CHANGE_LOG_CHANNEL, base.OWN)
		await self.change()
		self.switch()  # as the switch-over does
		await self.change()
		self.assertEqual(self.sent(base.OWN), [])

	async def test_a_default_channel_is_enough(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, base.DEFAULT)
		await self.change()
		self.assertEqual(len(self.sent(base.DEFAULT)), 1)
		self.set(ConfigMapping.LOG_CHANGES, "DISABLED")
		await self.change()
		self.assertEqual(len(self.sent(base.DEFAULT)), 1)

	async def test_a_broken_log_channel_does_not_break_the_change(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, 999)
		for _ in range(3) :
			await self.change()
		self.guild.fetch_channel.assert_awaited_once()

	async def test_entry_text(self) :
		text = setting_change({"AUTOMOD_LOG" : 5, "ping_on_thread_role" : "6", "X" : 7, "GONE" : None, "OFF" : False,
		                       "LONG" : "a\n[CONFIG CHANGE] faked\n" + "b" * 5000}, None).text
		for part in ("Someone changed", "`AUTOMOD_LOG`: <#5>", "`ping_on_thread_role`: <@&6>", "`X`: 7", "`GONE`: removed",
		             "`OFF`: False", "`LONG`: a [CONFIG CHANGE] faked b") :
			self.assertIn(part, text)
		self.assertLess(len(text), 1000)

	async def test_every_command_that_changes_a_setting_is_logged(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANNEL, base.DEFAULT)
		target = self.channels[base.OWN]
		role = SimpleNamespace(id=8, mention="<@&8>")
		inter = MagicMock(guild=self.guild, user=SimpleNamespace(id=1, mention="<@1>"))
		inter.response.send_message = AsyncMock()

		def pick(value) :
			return Choice(name=value, value=value)

		for command, cog, args, expected in (
				(Config.channel, Config, (pick("AUTOMOD_WARN_LOG"), target), f"`AUTOMOD_WARN_LOG`: <#{base.OWN}>"),
				(Config.roles, Config, (pick("FORUM_HELPER_ROLE"), role), "`FORUM_HELPER_ROLE`: <@&8>"),
				(Config.toggles, Config, (pick("CLEANUP_ENABLED"), pick("enabled")), "`CLEANUP_ENABLED`: ENABLED"),
				(Config.ignore, Config, (pick("add"), target), f"`IGNORED_CHANNELS`: added <#{base.OWN}>"),
				(Config.ignore, Config, (pick("remove"), target), f"`IGNORED_CHANNELS`: removed <#{base.OWN}>"),
				(ServerLogs.channel, ServerLogs, (pick("voice"), target), f"`LOG_VOICE_CHANNEL`: <#{base.OWN}>"),
				(ServerLogs.ignore, ServerLogs, (pick("add"), None, role), "`LOG_IGNORED_ROLES`: added <@&8>"),
				(ModuleSwitch.switch, ModuleSwitch, (pick("FORUMS"), pick("on")), "`MODULE_FORUMS`: ON"),
		) :
			with self.subTest(expected) :
				await command.callback(cog(None), inter, *args)
				await self.drain()
				self.assertIn(expected, self.sent(base.DEFAULT)[-1])

	async def test_picking_the_channel_switches_the_log_on(self) :
		self.switch()
		self.set(ConfigMapping.LOG_CHANGES, "DISABLED")
		inter = MagicMock(guild=self.guild, user=SimpleNamespace(id=1, mention="<@1>"))
		inter.response.send_message = AsyncMock()
		await ServerLogs.channel.callback(ServerLogs(None), inter, Choice(name="bot settings", value="bot settings"),
		                                  self.channels[base.OWN])
		self.assertTrue(ConfigData().get_toggle(base.GUILD, ConfigMapping.LOG_CHANGES))
		await self.drain()
		self.assertEqual(len(self.sent(base.OWN)), 1)
		self.assertEqual(LogRouter.channel_id(base.GUILD, ConfigMapping.CHANGE_LOG_CHANNEL), base.OWN)


class TestAutomodLog(unittest.IsolatedAsyncioTestCase) :

	async def test_the_forum_automod_log_pings_nobody(self) :
		channel = SimpleNamespace(send=AsyncMock())
		await send_layout(channel, MagicMock())
		allowed = channel.send.call_args.kwargs["allowed_mentions"]
		self.assertEqual(allowed.to_dict(), discord.AllowedMentions.none().to_dict())


if __name__ == "__main__" :
	unittest.main()
