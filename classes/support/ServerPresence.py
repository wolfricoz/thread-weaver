"""Which servers the bot has left. Their data is deleted 30 days later (RetentionPolicy.purge_servers), as the privacy
policy promises, so a server that comes back in time must be unmarked again: restore() when it joins, and the hourly
update as a backstop.
"""
import logging

from discord.ext.commands import Bot

from classes.kernel.ConfigData import ConfigData
from database.transactions.ServerTransactions import ServerTransactions


def mark_left(bot: Bot) -> int :
	"""Marks every server the bot is no longer in. Goes by the bot's own list, which keeps servers that are only
	unavailable because Discord has an outage. Returns how many were marked."""
	if not bot.is_ready() or not bot.guilds :
		return 0
	here = {guild.id for guild in bot.guilds}
	return sum(ServerTransactions().delete_soft(server_id) for server_id in ServerTransactions().get_all() if server_id not in here)


def restore(guild_id: int) -> bool :
	"""The bot is in this server (again): its data stays, and its settings are read back. True if it was marked."""
	server = ServerTransactions().get(guild_id)
	if server is None or server.deleted_at is None :
		return False
	ServerTransactions().update(guild_id, delete=False, active=True)
	ConfigData().load_guild(guild_id)
	logging.info(f"Server {guild_id} is back within its 30 days, so its data is kept.")
	return True
