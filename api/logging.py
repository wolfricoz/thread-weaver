"""Where the server's logs go and what is left out of them, for the dashboard (runbook item 11-3): what `/logging` sets up.

Members who are left out of the logs can be added and removed here, but the answers only say how many there are: these
routes don't give out member IDs. Bots, channels and roles are listed.
"""
from enum import StrEnum

import discord

from api.helpers.setup import ANY_CHANNEL, Body, Id, MAX_ID, asks, channel_of, member_of, not_found, readable, role_of, \
	setup_router, text_id, text_ids
from classes.automation.common import Refused
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import LOGGING
from classes.logging import Setup
from classes.logging.LogRouter import LogRouter
from classes.logging.Setup import LOG_KEYS
from resources.configs.ConfigMapping import ConfigMapping

router = setup_router()

# Without spaces, because they are part of an address: bot_settings.
CATEGORIES = {name.replace(" ", "_") : key for name, key in LOG_KEYS.items()}
Category = StrEnum("Category", {name.upper() : name for name in CATEGORIES})


class LogChannel(Body) :
	"""The channel for a kind of log; null to stop using one."""
	channel_id: Id | None


class Ignored(Body) :
	"""One thing to leave out of the logs: a channel or category, a role, or a member or bot."""
	channel_id: Id | None = None
	role_id: Id | None = None
	member_id: Id | None = None


def as_data(guild: discord.Guild) -> dict :
	found = {name : LogRouter.channel_id(guild.id, key) for name, key in CATEGORIES.items()}
	ids = {key : sorted(ConfigData().get_id_list(guild.id, key)) for key in Setup.IGNORE_LISTS}
	return {
		"channels" : [{"category" : name, "channel_id" : text_id(channel_id),
		               # True: the channel was deleted, so these logs aren't posted.
		               "missing"  : channel_id is not None and guild.get_channel_or_thread(channel_id) is None}
		              for name, channel_id in found.items()],
		"ignored"  : {"channel_ids" : text_ids(ids[ConfigMapping.LOG_IGNORED_CHANNELS]),
		              "role_ids"    : text_ids(ids[ConfigMapping.LOG_IGNORED_ROLES]),
		              "bot_ids"     : text_ids(ids[ConfigMapping.LOG_IGNORED_BOTS]),
		              "members"     : len(ids[ConfigMapping.LOG_IGNORED_USERS])},
		"limits"   : {"ignored" : Setup.MAX_IGNORED},
	}


@router.get("/logging/{guildid}")
async def get_logging(guildid: int, by: discord.Member = asks(LOGGING, permission="manage_guild")) :
	"""Where every kind of log goes, and what is left out."""
	return as_data(by.guild)


@router.put("/logging/{guildid}/channels/{category}")
async def set_log_channel(guildid: int, category: Category, change: LogChannel,
                          by: discord.Member = asks(LOGGING, permission="manage_guild")) :
	"""Chooses the channel for a kind of log. A kind without one goes to the `default` channel."""
	if change.channel_id is None :
		Setup.clear_channel(by.guild, by, CATEGORIES[category.value])
	else :
		Setup.set_channel(by.guild, by, CATEGORIES[category.value], channel_of(by.guild, change.channel_id))
	return as_data(by.guild)


@router.post("/logging/{guildid}/ignored", status_code=201)
async def ignore(guildid: int, new: Ignored, by: discord.Member = asks(LOGGING, permission="manage_guild")) :
	"""Leaves a channel, role, member or bot out of the logs. `message` says so, also when it already was."""
	if len([value for value in new.given().values() if value is not None]) != 1 :
		raise Refused("Send one of channel_id, role_id and member_id.")
	if new.channel_id is not None :
		chosen = ConfigMapping.LOG_IGNORED_CHANNELS, channel_of(by.guild, new.channel_id, ANY_CHANNEL).id
	elif new.role_id is not None :
		chosen = ConfigMapping.LOG_IGNORED_ROLES, role_of(by.guild, new.role_id).id
	else :
		user = await member_of(by.guild, new.member_id)
		chosen = ConfigMapping.LOG_IGNORED_BOTS if user.bot else ConfigMapping.LOG_IGNORED_USERS, user.id
	line, = Setup.ignore(by.guild, by, [chosen])
	if chosen[1] not in ConfigData().get_id_list(guildid, chosen[0]) :  # the list is full
		raise Refused(line.removeprefix("❌ "))
	return as_data(by.guild) | {"message" : readable(by.guild, line)}


@router.delete("/logging/{guildid}/ignored/{itemid}")
async def stop_ignoring(guildid: int, itemid: int, by: discord.Member = asks(LOGGING, permission="manage_guild")) :
	"""Logs this channel, role, member or bot again, also when it was deleted or left."""
	lists = Setup.lists_with(guildid, itemid) if itemid <= MAX_ID else []
	if not lists :
		raise not_found("Ignored item")
	Setup.ignore(by.guild, by, [(key, itemid) for key in lists], add=False)
	return as_data(by.guild)
