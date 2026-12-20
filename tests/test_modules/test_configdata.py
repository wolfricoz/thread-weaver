"""Baseline tests for ConfigData reads (classes/kernel/ConfigData.py): get_key and get_toggle.

Every config value is stored as a string, and these two functions decide what it means. Item 01-4 changes how
"on"/"yes"/"ENABLED" are read (Banwatch's TRUE_VALUES), so these tests pin today's answers first; the ones
marked "today" are expected to change there. The config table is stubbed out.
"""
import unittest
from unittest.mock import patch

from classes.kernel.ConfigData import ConfigData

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

	def test_enabled_and_on_stay_strings_today(self) :
		# Today: the list holds "ENABLED" in capitals but compares lowercase, so it never matches.
		self.assertEqual(self.key("ENABLED"), "ENABLED")
		self.assertEqual(self.key("on"), "on")
		self.assertEqual(self.key("yes"), "yes")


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

	def test_yes_is_not_on_today(self) :
		# Today: "yes" matches neither list. Banwatch's TRUE_VALUES (01-4) includes it.
		self.assertFalse(self.toggle("yes"))
		self.assertFalse(self.toggle("yes", expected="DISABLED"))

	def test_other_values_compare_to_expected(self) :
		self.assertTrue(self.toggle("CUSTOM", expected="custom"))
		self.assertFalse(self.toggle("5"))


class TestGuildCache(unittest.TestCase) :

	def test_int_guild_ids_miss_the_cache_today(self) :
		# Today: data is keyed by str(guild_id) but get_guild checks the int, so every read reloads from the
		# database. Pinned so a fix shows up here.
		config = ConfigData()
		loads = []

		def fake_load(gid) :
			loads.append(gid)
			config.data[str(gid)] = {"KEY" : "value"}

		with patch.object(config, "load_guild", side_effect=fake_load), patch.dict(config.data, clear=True) :
			self.assertEqual(config.get_guild(GUILD), {"KEY" : "value"})
			self.assertEqual(config.get_guild(GUILD), {"KEY" : "value"})
			self.assertEqual(loads, [GUILD, GUILD])
			self.assertEqual(config.get_guild(str(GUILD)), {"KEY" : "value"})
			self.assertEqual(len(loads), 2, "a str id hits the cache")


if __name__ == "__main__" :
	unittest.main()
