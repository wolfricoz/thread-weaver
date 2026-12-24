"""The Safety module for the dashboard (runbook item 11-3): what `/safety alerts`, `/panic maximum`, `/antinuke` and
`/raid` set up, through classes/safety/Setup.py and AntiNuke.py.

Only the server owner changes the alerts, panic mode and anti-nuke. Raid detection is for whoever may use panic mode, as
in Discord. Switching panic mode on or off, ending a raid and giving roles back act at once instead of setting something
up: they stay in Discord and have no route.

The trusted list is the one place where these routes return member IDs. Only someone who may use panic mode can read it,
and it holds IDs only.
"""
from typing import Annotated

import discord
from pydantic import Field, StrictBool

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, not_found, setup_router, text_id, text_ids
from classes.automation.common import Refused
from classes.kernel.Modules import SAFETY
from classes.kernel.StaffScopes import PANIC_MODE
from classes.safety import Alerts, AntiNuke, Panic, RaidDetection, Settings, Setup
from classes.safety.AntiNuke import Response, Threat
from resources.configs.ConfigMapping import ConfigMapping

router = setup_router()

ANY_CHANNEL = (discord.TextChannel, discord.ForumChannel, discord.VoiceChannel, discord.StageChannel,
               discord.CategoryChannel)
# What a request calls the numbers of raid detection.
RAID_NUMBERS = {
	"joins"           : ConfigMapping.RAID_JOINS,
	"join_seconds"    : ConfigMapping.RAID_JOIN_SECONDS,
	"messages"        : ConfigMapping.RAID_MESSAGES,
	"timeout_minutes" : ConfigMapping.RAID_TIMEOUT_MINUTES,
	"quiet_minutes"   : ConfigMapping.RAID_QUIET_MINUTES,
}


class OwnerSettings(Body) :
	"""What to change; anything left out stays. A channel of null: alerts only go to the owner's DMs."""
	alert_channel_id: Id | None = None
	# 0: panic mode lasts until someone ends it.
	panic_max_hours: Annotated[int, Field(ge=0, le=Panic.MAX_HOURS)] = 0


class AntiNukeSettings(Body) :
	"""What to change; anything left out stays. A limit of 0: that isn't watched."""
	enabled: StrictBool | None = None
	limits: dict[Threat, Annotated[int, Field(ge=0, le=AntiNuke.MAX_LIMIT)]] = {}
	responses: dict[Threat, Response] = {}


class Trusted(Body) :
	"""A member or bot of the server that anti-nuke ignores."""
	member_id: Id


class RaidSettings(Body) :
	"""What to change; anything left out stays."""
	enabled: StrictBool | None = None
	joins: int | None = None
	join_seconds: int | None = None
	messages: int | None = None
	timeout_minutes: int | None = None
	quiet_minutes: int | None = None
	panic: StrictBool | None = None


class RaidChannel(Body) :
	"""A channel, or a category with the channels in it, to lock in a raid."""
	channel_id: Id


def as_data(guild: discord.Guild) -> dict :
	channel = Alerts.channel(guild)
	return {
		"alert_channel_id" : text_id(channel.id if channel else None),
		"panic"            : {"on"        : Panic.state(guild.id) is not None,
		                      "max_hours" : Settings.number(guild.id, ConfigMapping.PANIC_MAX_HOURS, 0)},
		"antinuke"         : {
			"enabled"           : AntiNuke.is_on(guild.id),
			"window_minutes"    : AntiNuke.WINDOW // 60,
			"threats"           : [{"threat"   : threat, "label" : label, "default" : default,
			                        "limit"    : AntiNuke.limit_of(guild.id, threat),
			                        "response" : AntiNuke.response_to(guild.id, threat)}
			                       for threat, (default, label, _) in AntiNuke.WATCHED.items()],
			"responses"         : AntiNuke.RESPONSES,
			"trusted_ids"       : text_ids(AntiNuke.trusted(guild.id)),
			# What it can't stop: roles above the bot's own, and other bots with staff permissions.
			"unreachable_roles" : text_ids(role.id for role in AntiNuke.out_of_reach(guild)),
			"untrusted_bots"    : text_ids(bot.id for bot in AntiNuke.untrusted_bots(guild)),
		},
		"raid"             : {
			"enabled"     : RaidDetection.is_on(guild.id),
			"panic"       : Settings.switched_on(guild.id, ConfigMapping.RAID_PANIC),
			"channel_ids" : text_ids(channel.id for channel in RaidDetection.channels(guild)),
			**{name : RaidDetection.number(guild.id, key) for name, key in RAID_NUMBERS.items()},
			"limits"      : {name : RaidDetection.NUMBERS[key][1 :] for name, key in RAID_NUMBERS.items()},
		},
	}


@router.get("/safety/{guildid}")
async def get_safety(guildid: int, by: discord.Member = asks(SAFETY, scope=PANIC_MODE)) :
	"""Everything that is set for alerts, panic mode, anti-nuke and raid detection."""
	return as_data(by.guild)


@router.put("/safety/{guildid}")
async def change_safety(guildid: int, changes: OwnerSettings, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: changes where alerts go and how long panic mode can last."""
	given = changes.given()
	if "alert_channel_id" in given :
		Setup.set_alert_channel(by, channel_of(by.guild, changes.alert_channel_id))
	if "panic_max_hours" in given :
		Setup.set_panic_maximum(by, changes.panic_max_hours)
	return as_data(by.guild)


@router.put("/safety/{guildid}/antinuke")
async def change_antinuke(guildid: int, changes: AntiNukeSettings, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: switches anti-nuke on or off, and changes its limits and what happens then."""
	for threat, number in changes.limits.items() :
		Setup.set_limit(by, threat, number)
	for threat, response in changes.responses.items() :
		Setup.set_response(by, threat, response)
	if changes.enabled is not None :
		Setup.switch_antinuke(by, changes.enabled)
	return as_data(by.guild)


@router.post("/safety/{guildid}/antinuke/trusted", status_code=201)
async def trust(guildid: int, new: Trusted, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: lets anti-nuke ignore a member or bot of this server."""
	user = by.guild.get_member(new.member_id)
	if user is None :
		try :
			user = await by.guild.fetch_member(new.member_id)
		except discord.NotFound :
			raise not_found("Member") from None
	AntiNuke.trust(by, user)
	return as_data(by.guild)


@router.delete("/safety/{guildid}/antinuke/trusted/{memberid}")
async def untrust(guildid: int, memberid: int, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: takes someone off the trusted list, also when they left."""
	if memberid > MAX_ID or memberid not in AntiNuke.trusted(guildid) :
		raise not_found("Trusted member")
	AntiNuke.untrust(by, memberid)
	return as_data(by.guild)


@router.put("/safety/{guildid}/raid")
async def change_raid(guildid: int, changes: RaidSettings, by: discord.Member = asks(SAFETY, scope=PANIC_MODE)) :
	"""Switches raid detection on or off, and changes when it steps in."""
	numbers = {key : value for name, key in RAID_NUMBERS.items() if (value := getattr(changes, name)) is not None}
	if numbers or changes.panic is not None :
		Setup.set_raid(by, numbers, changes.panic)
	elif changes.enabled is None :
		raise Refused("Fill in at least one option.")
	if changes.enabled is not None :
		Setup.switch_raid(by, changes.enabled)
	return as_data(by.guild)


@router.post("/safety/{guildid}/raid/channels", status_code=201)
async def add_raid_channel(guildid: int, new: RaidChannel, by: discord.Member = asks(SAFETY, scope=PANIC_MODE)) :
	"""Adds a channel or category to the ones that are locked in a raid."""
	Setup.add_raid_channel(by, channel_of(by.guild, new.channel_id, ANY_CHANNEL))
	return as_data(by.guild)


@router.delete("/safety/{guildid}/raid/channels/{channelid}")
async def remove_raid_channel(guildid: int, channelid: int, by: discord.Member = asks(SAFETY, scope=PANIC_MODE)) :
	"""Takes a channel off that list."""
	channel = channel_of(by.guild, channelid, ANY_CHANNEL)
	if channel not in RaidDetection.channels(by.guild) :
		raise not_found("Channel")
	Setup.remove_raid_channel(by, channel)
	return as_data(by.guild)
