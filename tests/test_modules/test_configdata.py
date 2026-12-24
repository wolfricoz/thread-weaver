"""Tests for ConfigData reads (classes/kernel/ConfigData.py): get_key and get_toggle.

Every config value is stored as a string, and these two functions decide what it means. Since item 01-4 they
read on/off the way Banwatch does (TRUE_VALUES / FALSE_VALUES), so ENABLED, on and yes all count as on. The
config table is stubbed out.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.app_commands import Choice

from classes.kernel.ConfigData import ConfigData, FALSE_VALUES, TRUE_VALUES
from modules import Config as config_module

GUILD = 1234


class ConfigTestCase(unittest.TestCase) :

	def setUp(self) :
		self.rows: dict[str, str] = {}
		self.patch = patch.object(ConfigData, "get_guild", lambda _self, gid : dict(self.rows))
		self.patch.start()

	def tearDown(self) :
		self.patch.stop()

	def key(self, value, default=None) :
		self.rows["SOME_KEY"] = value
		return ConfigData().get_key(GUILD, "some_key", default)

	def toggle(self, value, expected="ENABLED", default="DISABLED") :
		if value is None :
			self.rows.pop("SOME_KEY", None)
		else :
			self.rows["SOME_KEY"] = value
		return ConfigData().get_toggle(GUILD, "some_key", expected, default)


class TestGetKey(ConfigTestCase) :

	def test_missing_or_empty_gives_the_default(self) :
		self.assertEqual(ConfigData().get_key(GUILD, "missing", "fallback"), "fallback")
		self.assertEqual(self.key("", "fallback"), "fallback")

	def test_keys_are_case_insensitive(self) :
		self.rows["SOME_KEY"] = "value"
		self.assertEqual(ConfigData().get_key(GUILD, "Some_Key"), "value")

	def test_numbers_become_ints(self) :
		self.assertEqual(self.key("123456789012345678"), 123456789012345678)
		self.assertEqual(self.key("30"), 30)

	def test_one_and_zero_become_booleans(self) :
		self.assertIs(self.key("1"), True)
		self.assertIs(self.key("0"), False)

	def test_true_and_false_become_booleans(self) :
		self.assertIs(self.key("true"), True)
		self.assertIs(self.key("TRUE"), True)
		self.assertIs(self.key("False"), False)

	def test_other_text_is_returned_as_is(self) :
		self.assertEqual(self.key("Hello {user}"), "Hello {user}")

	def test_every_on_off_spelling_becomes_a_boolean(self) :
		# Before 01-4, "ENABLED", "on" and "yes" came back as strings.
		for value in ["ENABLED", "enabled", "on", "ON", "yes", "Yes", " true "] :
			with self.subTest(value=value) :
				self.assertIs(self.key(value), True)
		for value in ["DISABLED", "off", "no", "NO", " false "] :
			with self.subTest(value=value) :
				self.assertIs(self.key(value), False)

	def test_spellings_match_banwatch(self) :
		self.assertEqual(TRUE_VALUES, {"true", "1", "on", "enabled", "yes"})
		self.assertEqual(FALSE_VALUES, {"false", "0", "off", "disabled", "no"})


class TestGetToggle(ConfigTestCase) :

	def test_on_values(self) :
		for value in ["ENABLED", "enabled", "TRUE", "true", "1", "ON", "on"] :
			with self.subTest(value=value) :
				self.assertTrue(self.toggle(value))
				self.assertFalse(self.toggle(value, expected="DISABLED"))

	def test_off_values(self) :
		for value in ["DISABLED", "disabled", "FALSE", "false", "0", "OFF", "off"] :
			with self.subTest(value=value) :
				self.assertFalse(self.toggle(value))
				self.assertTrue(self.toggle(value, expected="DISABLED"))

	def test_missing_uses_the_default(self) :
		self.assertFalse(self.toggle(None))
		self.assertTrue(self.toggle(None, default="ENABLED"))

	def test_yes_and_no(self) :
		# Before 01-4, "yes" and "no" matched neither list.
		self.assertTrue(self.toggle("yes"))
		self.assertFalse(self.toggle("yes", expected="DISABLED"))
		self.assertFalse(self.toggle("no"))
		self.assertTrue(self.toggle("no", expected="DISABLED"))

	def test_other_values_compare_to_expected(self) :
		self.assertTrue(self.toggle("CUSTOM", expected="custom"))
		self.assertFalse(self.toggle("5"))


class TestGuildCache(unittest.TestCase) :

	def test_a_guild_is_loaded_once(self) :
		# Before 01-5, data was keyed by str(guild_id) but get_guild checked the int, so every read reloaded
		# from the database.
		config = ConfigData()
		loads = []

		def fake_load(gid) :
			loads.append(gid)
			config.data[str(gid)] = {"KEY" : "value"}

		with patch.object(config, "load_guild", side_effect=fake_load), patch.dict(config.data, clear=True) :
			self.assertEqual(config.get_guild(GUILD), {"KEY" : "value"})
			self.assertEqual(config.get_guild(GUILD), {"KEY" : "value"})
			self.assertEqual(config.get_guild(str(GUILD)), {"KEY" : "value"})
			self.assertEqual(loads, [GUILD], "int and str ids both hit the cache after the first load")


class TestDeletedChannel(unittest.TestCase) :

	def test_asks_discord_once(self) :
		"""It used to ask again without end when the configured channel was deleted."""
		guild = MagicMock(id=1)
		guild.get_channel.return_value = None
		guild.fetch_channel = AsyncMock(side_effect=[discord.NotFound(MagicMock(status=404), "Unknown Channel")])
		with patch.dict(ConfigData().data, {"1" : {"CLEANUP_LOG" : "5"}}), \
				patch("classes.kernel.ConfigData.find_first_accessible_text_channel"), \
				patch("classes.kernel.ConfigData.send_message", new=AsyncMock()) as send :
			self.assertIsNone(asyncio.run(ConfigData().get_channel(guild, "CLEANUP_LOG")))
		self.assertEqual(guild.fetch_channel.await_count, 1)
		send.assert_awaited_once()


class TestTogglesCommand(unittest.TestCase) :
	"""/config toggles stores the value, logs the change and always answers the user."""

	def run_toggle(self, key, action) :
		stored, replies = [], []
		interaction = SimpleNamespace(guild=SimpleNamespace(id=GUILD), user=SimpleNamespace(mention="<@1>"))
		cog = config_module.Config(bot=None)
		transactions = SimpleNamespace(toggle_add=lambda gid, k, v : stored.append((gid, k, v)))
		with patch.object(config_module, "ConfigTransactions", lambda : transactions), \
				patch.object(config_module, "Queue", lambda : SimpleNamespace(add=lambda coro : coro.close())), \
				patch.object(config_module, "send_response",
				             AsyncMock(side_effect=lambda i, text, **kw : replies.append(text))) :
			asyncio.run(cog.toggles.callback(cog, interaction, Choice(name=key, value=key),
			                                 Choice(name=action, value=action)))
		return stored, replies

	def test_enable_and_disable_both_answer(self) :
		for action in ("enabled", "disabled") :
			with self.subTest(action=action) :
				stored, replies = self.run_toggle("CLEANUP_ENABLED", action)
				self.assertEqual(stored, [(GUILD, "CLEANUP_ENABLED", action.upper())])
				self.assertEqual(replies, [f"CLEANUP_ENABLED has been set to {action}"])


if __name__ == "__main__" :
	unittest.main()
