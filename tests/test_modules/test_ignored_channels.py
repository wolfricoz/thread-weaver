"""Tests for the IGNORED_CHANNELS id-list helpers on ConfigData. The database is stubbed out."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from classes.kernel.ConfigData import ConfigData
from resources.configs.ConfigMapping import ConfigMapping

GUILD = 1234


class FakeStore :
	"""Stands in for the config table so the helpers can be tested without a database."""

	def __init__(self) :
		self.rows: dict[str, str] = {}

	def get_guild(self, guild_id) :
		return dict(self.rows)

	def add_key(self, guild_id, key, value, overwrite=False) :
		self.rows[key] = str(value)

	def remove_key(self, guild_id, key) :
		self.rows.pop(key, None)


class TestIgnoredChannels(unittest.TestCase) :

	def setUp(self) :
		self.store = FakeStore()
		self.patches = [
			patch.object(ConfigData, "get_guild", lambda _self, gid : self.store.get_guild(gid)),
			patch.object(ConfigData, "add_key", lambda _self, *a, **kw : self.store.add_key(*a, **kw)),
			patch.object(ConfigData, "remove_key", lambda _self, *a : self.store.remove_key(*a)),
		]
		for p in self.patches :
			p.start()

	def tearDown(self) :
		for p in self.patches :
			p.stop()

	def test_add_remove_round_trip(self) :
		key = ConfigMapping.IGNORED_CHANNELS
		self.assertTrue(ConfigData().add_to_id_list(GUILD, key, 20))
		self.assertTrue(ConfigData().add_to_id_list(GUILD, key, 10))
		self.assertFalse(ConfigData().add_to_id_list(GUILD, key, 10))
		self.assertEqual(self.store.rows[key], "10,20")
		self.assertEqual(ConfigData().get_id_list(GUILD, key), {10, 20})

		self.assertTrue(ConfigData().remove_from_id_list(GUILD, key, 10))
		self.assertFalse(ConfigData().remove_from_id_list(GUILD, key, 10))
		self.assertTrue(ConfigData().remove_from_id_list(GUILD, key, 20))
		self.assertNotIn(key, self.store.rows, "an empty list should remove the row")

	def test_get_id_list_skips_junk(self) :
		self.store.rows[ConfigMapping.IGNORED_CHANNELS] = "10, ,abc,20"
		self.assertEqual(ConfigData().get_id_list(GUILD, ConfigMapping.IGNORED_CHANNELS), {10, 20})

	def test_is_ignored(self) :
		self.store.rows[ConfigMapping.IGNORED_CHANNELS] = "100"
		guild = SimpleNamespace(id=GUILD)
		self.assertTrue(ConfigData().is_ignored(SimpleNamespace(id=100, guild=guild)))
		self.assertTrue(ConfigData().is_ignored(SimpleNamespace(id=5, parent_id=100, guild=guild)))
		self.assertFalse(ConfigData().is_ignored(SimpleNamespace(id=5, parent_id=200, guild=guild)))
		self.assertFalse(ConfigData().is_ignored(SimpleNamespace(id=100)), "DM channels have no guild")


if __name__ == "__main__" :
	unittest.main()
