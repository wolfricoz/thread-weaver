"""The settings every server has, whatever modules it uses, for the dashboard (runbook item 11-3): what `/config timezone`
and `/config ignore` do.

The dashboard writes other plain settings to the config table itself and then calls /config/{guildid}/refresh. These two
have routes because more happens than a write: a new time zone moves what is booked at a set time, and only forums and
text channels of the server can be ignored.
"""
from typing import Annotated

import discord
from pydantic import Field

from api.helpers.setup import Body, FORUM, Id, MAX_ID, TEXT, asks, channel_of, not_found, setup_router, text_ids
from classes.automation.common import Refused, log_changes_by
from classes.kernel import ServerTime
from classes.kernel.ConfigData import ConfigData
from resources.configs.ConfigMapping import ConfigMapping

router = setup_router()

IGNORED = ConfigMapping.IGNORED_CHANNELS


class TimeZone(Body) :
	"""A time zone's name, such as Europe/Amsterdam, or just its city."""
	timezone: Annotated[str, Field(max_length=100)]


class IgnoredChannel(Body) :
	"""A forum or text channel whose threads the bot must leave alone."""
	channel_id: Id


def as_data(guild: discord.Guild) -> dict :
	return {"timezone"            : ServerTime.zone_name(guild.id),
	        "ignored_channel_ids" : text_ids(sorted(ConfigData().get_id_list(guild.id, IGNORED)))}


@router.get("/settings/{guildid}")
async def get_settings(guildid: int, by: discord.Member = asks(permission="manage_guild")) :
	"""The time zone, the ignored channels, and the names of all time zones."""
	return as_data(by.guild) | {"timezones" : ServerTime.names()}


@router.put("/settings/{guildid}/timezone")
async def set_timezone(guildid: int, change: TimeZone, by: discord.Member = asks(permission="manage_guild")) :
	"""Sets the server's time zone, for everything the bot does at a set time."""
	name = ServerTime.set_zone(guildid, change.timezone)
	if name is None :
		raise Refused("I don't know that time zone.")
	log_changes_by(by.guild, by, {ConfigMapping.TIMEZONE : name})
	return as_data(by.guild)


@router.post("/settings/{guildid}/ignored", status_code=201)
async def ignore_channel(guildid: int, new: IgnoredChannel, by: discord.Member = asks(permission="manage_guild")) :
	"""Leaves the threads in a channel alone: no automod, reminders, pings, clean-up or recovery."""
	channel = channel_of(by.guild, new.channel_id, (*TEXT, *FORUM))
	if not ConfigData().add_to_id_list(guildid, IGNORED, channel.id) :
		raise Refused(f"{channel.mention} is already ignored.")
	log_changes_by(by.guild, by, {IGNORED : f"added {channel.mention}"})
	return as_data(by.guild)


@router.delete("/settings/{guildid}/ignored/{channelid}")
async def stop_ignoring_channel(guildid: int, channelid: int, by: discord.Member = asks(permission="manage_guild")) :
	"""Takes a channel off that list, also when it was deleted."""
	if channelid > MAX_ID or not ConfigData().remove_from_id_list(guildid, IGNORED, channelid) :
		raise not_found("Ignored channel")
	log_changes_by(by.guild, by, {IGNORED : f"removed <#{channelid}>"})
	return as_data(by.guild)
