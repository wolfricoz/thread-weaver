"""Telling a server when its settings changed. The notice goes through LogRouter as a "bot settings" entry."""
import logging
from abc import ABC, abstractmethod

import discord

from classes.kernel.ConfigData import ConfigData
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import setting_change
from resources.configs.ConfigMapping import ConfigMapping


class ConfigUtils(ABC):

	@staticmethod
	@abstractmethod
	async def log_change(guild: discord.Guild, changes: dict, user_name: str = None) :
		"""Logs changed settings: {key: new value}, None for a removed key. A coroutine, so callers can queue it.

		The LOG_CONFIG_CHANGES toggle decides. A server that never set it had no log before, and still doesn't
		until it picks a default log channel."""
		logging.info(f"Configuration changed in guild {guild.id}: {changes} by user {user_name}")
		unset = "ENABLED" if LogRouter.channel_id(guild.id, ConfigMapping.LOG_CHANNEL) else "DISABLED"
		if ConfigData().get_toggle(guild.id, ConfigMapping.LOG_CHANGES, default=unset) :
			LogRouter.post(guild, LogCategory.BOT_SETTINGS, setting_change(changes, user_name), carry_over=True)
