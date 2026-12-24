"""This class is for the guild's Config data, which is stored in the database. It is used to store and retrieve data from the database."""
import json
import logging
import os

import discord
from discord import CategoryChannel, ForumChannel, StageChannel, TextChannel, Thread, VoiceChannel
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import find_first_accessible_text_channel

from classes.kernel.Queue import Singleton
from database.transactions.ConfigTransactions import ConfigTransactions
from database.transactions.ServerTransactions import ServerTransactions
from resources.configs.ConfigMapping import ConfigMapping
from project.data import BOT_NAME


# Every spelling a stored value may use for on/off, as in Banwatch's configdata.py. The table holds strings, and
# over time values were written as ENABLED/DISABLED, TRUE/FALSE, 1/0 and on/off; all of them read the same.
TRUE_VALUES = frozenset({"true", "1", "on", "enabled", "yes"})
FALSE_VALUES = frozenset({"false", "0", "off", "disabled", "no"})


# Every spelling a stored value may use for on/off, as in Banwatch's configdata.py. The table holds strings, and
# over time values were written as ENABLED/DISABLED, TRUE/FALSE, 1/0 and on/off; all of them read the same.
TRUE_VALUES = frozenset({"true", "1", "on", "enabled", "yes"})
FALSE_VALUES = frozenset({"false", "0", "off", "disabled", "no"})


class KeyNotFound(Exception) :
	def __init__(self, key) :
		self.key = key
		super().__init__(f"Key {key} not found in Config")


class ConfigData(metaclass=Singleton) :
	"""This class generates the Config file, with functions to change and get values from it"""

	configcontroller = ConfigTransactions()
	data = {}

	async def migrate(self) :
		if not os.path.isdir("configs") :
			logging.info("Configs directory not found")
			return
		for file in os.listdir("configs") :
			if file.endswith(".json") :
				try :
					serverid = file[:-5]
					if not serverid.isnumeric() :
						continue
					guild = ServerTransactions().get(int(serverid))
					if guild is None :
						ServerTransactions().add(int(serverid), "None", "None", 0, "None", False)
						continue
					logging.info(f"Migrating Config for {serverid}")
					with open(f"configs/{file}", "r") as f :
						config = json.load(f)
						for key, value in config.items() :
							if key.lower() == "name" :
								continue
							self.add_key(serverid, key, value, overwrite=True)
					os.remove(f"configs/{file}")
					self.load_guild(serverid)
				except Exception as e :
					logging.error(e, exc_info=True)

	# os.rmdir("configs")
	def reload(self) :
		"""Reloads the Config data from the database"""
		self.data = {}
		for guild in ServerTransactions().get_all() :
			try:
				self.load_guild(guild)
			except Exception as e :
				logging.error(e, exc_info=True)

	def load(self, guilds) :
		self.data = {}
		for guild in guilds :
			self.load_guild(guild.id)

	def load_guild(self, serverid) :
		"""Loads the Config for a guild"""
		config = self.configcontroller.server_config_get(serverid)
		self.data[str(serverid)] = {}

		for item in config :
			self.data[str(serverid)][item.key.upper()] = item.value

	def add_key(self, serverid, key, value: str | bool | int, overwrite=False) :
		"""Adds a key to the Config"""

		self.configcontroller.config_unique_add(serverid, key, value, overwrite=overwrite)
		self.load_guild(serverid)

	def remove_key(self, serverid, key) :
		"""Removes a key from the Config"""
		self.configcontroller.config_unique_remove(serverid, key)
		self.load_guild(serverid)

	def update_key(self, serverid, key, value) :
		"""Updates a key in the Config"""
		self.configcontroller.config_update(serverid, key, value)
		self.load_guild(serverid)

	def get_key(self, serverid, key, default=None) :
		"""Gets a key from the Config: on/off spellings become booleans, numbers become ints, other text is
		returned as it is. Returns the default when the key is unset or empty."""
		guild = self.get_guild(serverid)
		value = guild.get(key.upper(), default)
		if not value :
			return default

		if isinstance(value, bool) :
			return value
		if not isinstance(value, str) :
			# The column is a string, but a bool/int written straight through the ORM comes back as-is.
			return value

		normalised = value.strip().lower()
		# Booleans first: "1"/"0" are boolean spellings here, so they never reach the numeric branch.
		if normalised in TRUE_VALUES :
			return True
		if normalised in FALSE_VALUES :
			return False
		if value.strip().isnumeric() :
			return int(value.strip())

		return value

	def get_toggle(self, guildid: int, key: str, expected: str = "ENABLED", default: str = "DISABLED") -> bool :
		"""Reads a key as an on/off toggle, tolerating every spelling in TRUE_VALUES/FALSE_VALUES.

		:param expected: the state being asked about: ``get_toggle(g, k)`` answers "is this on?"
		:param default: what an unset key counts as.
		"""
		value = str(self.get_key(guildid, key, default)).strip().lower()

		if value in TRUE_VALUES :
			return expected.upper() == "ENABLED"
		if value in FALSE_VALUES :
			return expected.upper() == "DISABLED"
		return value == expected.lower()

	# == ID lists ==
	# A list key is one config row holding comma-separated IDs, so it rides the same cache as every
	# other key. 1980 characters fits roughly a hundred snowflakes.

	def get_id_list(self, guild_id: int, key: str) -> set[int] :
		"""Returns the IDs stored under a list key, or an empty set if it isn't set."""
		raw = self.get_guild(guild_id).get(key.upper())
		if not raw :
			return set()
		return {int(part) for part in str(raw).split(",") if part.strip().isnumeric()}

	def set_id_list(self, guild_id: int, key: str, ids: set[int]) :
		"""Stores the IDs under a list key; an empty set removes the key."""
		if not ids :
			self.remove_key(guild_id, key.upper())
			return
		self.add_key(guild_id, key.upper(), ",".join(str(i) for i in sorted(ids)), overwrite=True)

	def add_to_id_list(self, guild_id: int, key: str, item_id: int) -> bool :
		"""Adds an ID to a list key. Returns False if it was already there."""
		ids = self.get_id_list(guild_id, key)
		if item_id in ids :
			return False
		self.set_id_list(guild_id, key, ids | {item_id})
		return True

	def remove_from_id_list(self, guild_id: int, key: str, item_id: int) -> bool :
		"""Removes an ID from a list key. Returns False if it wasn't there."""
		ids = self.get_id_list(guild_id, key)
		if item_id not in ids :
			return False
		self.set_id_list(guild_id, key, ids - {item_id})
		return True

	def is_ignored(self, channel) -> bool :
		"""
		True if Forum Manager should leave this channel alone: it is listed in IGNORED_CHANNELS,
		or it is a thread whose parent channel is.
		"""
		guild = getattr(channel, "guild", None)
		if guild is None :
			return False
		ignored = self.get_id_list(guild.id, ConfigMapping.IGNORED_CHANNELS)
		if not ignored :
			return False
		return channel.id in ignored or getattr(channel, "parent_id", None) in ignored

	def get_key_or_none(self, serverid, key) :
		"""Gets a key from the Config, returns None if not found"""
		return self.get_key(serverid, key)


	async def get_channel(self, guild: discord.Guild, channel_type: str = "modchannel", optional = False) -> None | VoiceChannel | StageChannel | ForumChannel | TextChannel | CategoryChannel | Thread :
		"""Gets the channel from the Config"""
		channel_id = self.get_key_or_none(guild.id, channel_type)
		if not isinstance(channel_id, int) :

			if isinstance(channel_id, str) and channel_id.isnumeric() :
				channel_id = int(channel_id)
			else :
				channel_id = None

		if channel_id is None :
			channel = find_first_accessible_text_channel(guild)
			if channel is None:
				channel = guild.owner
			if optional:
				return None
			await send_message(channel,
			                   f"No `{channel_type}` channel set for {guild.name}, please set it up using the /Config command")
			return None
		channel = guild.get_channel(channel_id)
		if channel is None:
			attempts = 0
			while attempts < 3 and channel is None:
				try:
					channel = await guild.fetch_channel(channel_id)
				except discord.NotFound:
					continue
				except discord.HTTPException:
					return None
		if channel is None :
			channel = find_first_accessible_text_channel(guild)
			if channel is None:
				channel = guild.owner

			await send_message(channel,
			                   f"{BOT_NAME} could not fetch the `{channel_type}` channel with id {channel_id} in {guild.name}, please verify it exists and is accessible by the bot. If it does then discord may be having issues.")
			return None
		return channel

	def get_guild(self, guild_id: int) -> dict[str, str | bool | int] :
		# The cache is keyed by str(guild_id); checking the int here missed it, so every read went to the database.
		if str(guild_id) not in self.data :
			self.load_guild(guild_id)
		return self.data.get(str(guild_id), {})

