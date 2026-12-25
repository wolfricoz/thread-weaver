"""Setting up the logs: the write path of `/logging` and the dashboard (runbook items 04-1 and 11-3).

Whoever calls these checks that the member has Manage Server. A refusal is raised with its reason, and every change is
logged with who made it.
"""
import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import Refused, log_changes_by
from classes.kernel.ConfigData import ConfigData
from classes.logging.LogRouter import CHANNEL_KEYS, LogRouter
from classes.support.PermissionNotice import humanize_permission
from resources.configs.ConfigMapping import ConfigMapping

DEFAULT = "default"
LOG_KEYS = {DEFAULT : ConfigMapping.LOG_CHANNEL, **CHANNEL_KEYS}
# What an ignore list is called, and how its entries are shown.
IGNORE_LISTS = {
	ConfigMapping.LOG_IGNORED_CHANNELS : ("Channels", "<#{}>"),
	ConfigMapping.LOG_IGNORED_ROLES    : ("Roles", "<@&{}>"),
	ConfigMapping.LOG_IGNORED_USERS    : ("Members", "<@{}>"),
	ConfigMapping.LOG_IGNORED_BOTS     : ("Bots", "<@{}>"),
}
# A list is one config value of at most 1980 characters: 90 IDs of 20 digits and a comma fit.
MAX_IGNORED = 90


def set_channel(guild: discord.Guild, by: discord.abc.User, key: str, channel: discord.TextChannel) -> None :
	"""Sends this kind of log (a key of LOG_KEYS) to the channel."""
	missing = check_missing_channel_permissions(channel, ["view_channel", "send_messages"])
	if missing :
		raise Refused(f"I need {' and '.join(f'**{humanize_permission(p)}**' for p in missing)} in {channel.mention} to "
		              f"post logs there.")
	ConfigData().add_key(guild.id, key, channel.id, overwrite=True)
	if key == ConfigMapping.CHANGE_LOG_CHANNEL :
		ConfigData().add_key(guild.id, ConfigMapping.LOG_CHANGES, "ENABLED", overwrite=True)
	LogRouter.unblock(channel.id)
	log_changes_by(guild, by, {key : channel.id})


def clear_channel(guild: discord.Guild, by: discord.abc.User, key: str) -> bool :
	"""Takes the channel of this kind of log away. False if it had none."""
	if LogRouter.channel_id(guild.id, key) is None :
		return False
	ConfigData().remove_key(guild.id, key)
	log_changes_by(guild, by, {key : None})
	return True


def lists_with(guild_id: int, item: int) -> list[str] :
	"""The ignore lists that have this ID."""
	return [key for key in IGNORE_LISTS if item in ConfigData().get_id_list(guild_id, key)]


def ignore(guild: discord.Guild, by: discord.abc.User, chosen: list[tuple[str, int]], add: bool = True) -> list[str] :
	"""Leaves these out of the logs, or no longer: (a key of IGNORE_LISTS, ID). Returns a line about each."""
	guild_id, changed, lines = guild.id, {}, []
	for key, item in chosen :
		mention = IGNORE_LISTS[key][1].format(item)
		ids = ConfigData().get_id_list(guild_id, key)
		if add and item not in ids and len(ids) >= MAX_IGNORED :
			lines.append(f"❌ {mention}: this list is full ({MAX_IGNORED}).")
		elif add :
			added = ConfigData().add_to_id_list(guild_id, key, item)
			lines.append(f"{mention} is {'now' if added else 'already'} left out of the logs.")
			if added :
				changed[key] = f"added {mention}"
		elif ConfigData().remove_from_id_list(guild_id, key, item) :
			lines.append(f"{mention} is logged again.")
			changed[key] = f"removed {mention}"
		else :
			lines.append(f"{mention} isn't ignored.")
	if changed :
		log_changes_by(guild, by, changed)
	return lines
