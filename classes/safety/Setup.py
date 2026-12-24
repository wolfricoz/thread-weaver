"""Changing the settings of the Safety module: the one write path, for modules/Safety.py and api/safety.py (item 11-3).

Each function takes the member who asks (`by`), raises Refused with the reason, saves and logs the change. Only the
server owner changes the alerts, panic mode and anti-nuke: whoever takes over a staff account could otherwise switch
the protection off first. The trusted list is in AntiNuke.py and checks the same.
"""
import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import Refused, log_changes_by
from classes.kernel.ConfigData import ConfigData
from classes.safety import AntiNuke, Panic, RaidDetection, Settings
from classes.safety.AntiNuke import Response, Threat
from classes.support.PermissionNotice import humanize_permission
from resources.configs.ConfigMapping import ConfigMapping


def owner_only(by: discord.Member) -> None :
	if by.id != by.guild.owner_id :
		raise Refused("Only the server owner can change this.")


def _switch(on: bool) -> str :
	return "ENABLED" if on else "DISABLED"


def _save(by: discord.Member, key: str, value: str | int | None) -> None :
	Settings.save(by.guild.id, key, value)
	log_changes_by(by.guild, by, {key : value})


# == Only the owner ==

def set_alert_channel(by: discord.Member, channel: discord.TextChannel | None) -> None :
	"""Where alerts go besides the owner's DMs; None for only those."""
	owner_only(by)
	if channel and (missing := check_missing_channel_permissions(channel, ["view_channel", "send_messages"])) :
		raise Refused(f"I need {' and '.join(f'**{humanize_permission(p)}**' for p in missing)} in {channel.mention} "
		              f"to post alerts there.")
	Settings.save(by.guild.id, ConfigMapping.SAFETY_ALERT_CHANNEL, channel.id if channel else None)
	log_changes_by(by.guild, by, {ConfigMapping.SAFETY_ALERT_CHANNEL : f"#{channel.name}" if channel else None})


def set_panic_maximum(by: discord.Member, hours: int) -> None :
	owner_only(by)
	Panic.set_maximum(by.guild.id, hours)
	log_changes_by(by.guild, by, {ConfigMapping.PANIC_MAX_HOURS : hours or None})


def switch_antinuke(by: discord.Member, on: bool) -> None :
	owner_only(by)
	_save(by, ConfigMapping.ANTINUKE_ENABLED, _switch(on))


def set_limit(by: discord.Member, threat: Threat, number: int) -> None :
	owner_only(by)
	_save(by, AntiNuke.LIMIT_KEYS[threat], number)


def set_response(by: discord.Member, threat: Threat, response: Response) -> None :
	owner_only(by)
	_save(by, AntiNuke.RESPONSE_KEYS[threat], response.value.upper())


# == Raid detection: for whoever may use panic mode ==

def switch_raid(by: discord.Member, on: bool) -> None :
	_save(by, ConfigMapping.RAID_ENABLED, _switch(on))


def set_raid(by: discord.Member, numbers: dict[str, int], panic: bool | None = None) -> None :
	"""`numbers` are keys of RaidDetection.NUMBERS. Raises Refused when there is nothing to change."""
	for key, value in numbers.items() :
		_, lowest, highest = RaidDetection.NUMBERS[key]
		if not lowest <= value <= highest :
			raise Refused(f"{key} can be {lowest} to {highest}.")
	changes = numbers if panic is None else numbers | {ConfigMapping.RAID_PANIC : _switch(panic)}
	if not changes :
		raise Refused("Fill in at least one option. `/raid status` shows what is set now.")
	for key, value in changes.items() :
		Settings.save(by.guild.id, key, value)
	log_changes_by(by.guild, by, changes)


def add_raid_channel(by: discord.Member, channel: discord.abc.GuildChannel) -> None :
	guild_id, key = by.guild.id, ConfigMapping.RAID_CHANNELS
	if len(ConfigData().get_id_list(guild_id, key)) >= RaidDetection.MAX_CHANNELS :
		raise Refused(f"The list can hold {RaidDetection.MAX_CHANNELS} channels. Pick a category instead.")
	if not ConfigData().add_to_id_list(guild_id, key, channel.id) :
		raise Refused(f"{channel.mention} is on the list already.")
	log_changes_by(by.guild, by, {key : f"added #{channel.name}"})


def remove_raid_channel(by: discord.Member, channel: discord.abc.GuildChannel) -> None :
	if not ConfigData().remove_from_id_list(by.guild.id, ConfigMapping.RAID_CHANNELS, channel.id) :
		raise Refused(f"{channel.mention} isn't on the list.")
	log_changes_by(by.guild, by, {ConfigMapping.RAID_CHANNELS : f"removed #{channel.name}"})
