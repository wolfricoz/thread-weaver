"""Sticky messages and scheduled locks for the dashboard (runbook item 11-3): what `/sticky` and `/schedule lock` do,
through classes/utility.

Locks go per channel: a member needs the scope in the channel, and for a category in every channel in it. The lists only
have the channels that the member may change, like the commands. Locking a channel now (`/lock`) stays in Discord.
"""
import json
from typing import Annotated

import discord
from pydantic import Field

from api.embeds import require_embed
from api.helpers.setup import ANY_CHANNEL, Body, Id, MAX_ID, asks, channel_of, log, not_found, readable, setup_router, \
	text_id
from classes.automation.common import Refused
from classes.kernel import ServerTime
from classes.kernel.Modules import UTILITY
from classes.kernel.StaffScopes import LOCK_CHANNELS, MANAGE_STICKY, has_scope
from classes.safety import Lockdown
from classes.safety.Background import spawn
from classes.support import ClockTimes
from classes.utility import ChannelLocks, LockSchedules, Sticky
from classes.utility.LockTexts import failures
from database.database import LockSchedules as Schedule, StickyMessages
from database.transactions.StickyTransactions import StickyTransactions
from resources.configs.Limits import DISCORD_MESSAGE_LIMIT

router = setup_router()

LockMessage = Annotated[str, Field(max_length=ChannelLocks.MAX_MESSAGE)]


class Button(Body) :
	"""A link button."""
	label: Annotated[str, Field(min_length=1, max_length=Sticky.MAX_LABEL)]
	link: Annotated[str, Field(min_length=1, max_length=Sticky.MAX_LINK)]


class StickyMessage(Body) :
	"""The whole message: a text, a saved embed, or both. Buttons need premium."""
	text: Annotated[str, Field(max_length=DISCORD_MESSAGE_LIMIT)] | None = None
	embed_id: Id | None = None
	buttons: Annotated[list[Button], Field(max_length=Sticky.MAX_BUTTONS)] = []


class NewSchedule(Body) :
	"""Hours at which a channel, or every channel in a category, is locked."""
	channel_id: Id
	# Times such as 22:00, on the server's clock.
	lock: Annotated[str, Field(max_length=20)]
	unlock: Annotated[str, Field(max_length=20)]
	# The days it locks on; 0 is Monday.
	days: Annotated[list[Annotated[int, Field(ge=0, le=6)]], Field(min_length=1, max_length=7)] = list(range(7))
	lock_message: LockMessage = ""
	unlock_message: LockMessage = ""


# == Sticky messages ==

def sticky_data(row: StickyMessages) -> dict :
	return {"channel_id" : str(row.channel_id), "text" : row.text, "embed_id" : text_id(row.embed_id),
	        "buttons"    : [{"label" : label, "link" : link} for label, link in json.loads(row.buttons or "[]")],
	        "active"     : Sticky.is_active(row.channel_id)}  # False: the server needs premium for this one


@router.get("/utility/{guildid}/sticky")
async def list_sticky(guildid: int, by: discord.Member = asks(UTILITY, scope=MANAGE_STICKY)) :
	"""The sticky messages in the channels where this member can change them."""
	return {"messages" : [sticky_data(row) for row in Sticky.for_guild(by.guild)
	                      if has_scope(by, MANAGE_STICKY, by.guild.get_channel(row.channel_id))],
	        "limits"   : {"free" : Sticky.FREE_LIMIT, "text" : DISCORD_MESSAGE_LIMIT, "buttons" : Sticky.MAX_BUTTONS}}


@router.put("/utility/{guildid}/sticky/{channelid}")
async def set_sticky(guildid: int, channelid: int, message: StickyMessage,
                     by: discord.Member = asks(UTILITY, scope=MANAGE_STICKY)) :
	"""Keeps this message at the bottom of the channel, instead of the one that is there."""
	channel = channel_of(by.guild, channelid)
	embed = "" if message.embed_id is None else require_embed(guildid, message.embed_id).name
	Sticky.check_place(by, channel)
	buttons = "\n".join(f"{' '.join(button.label.split())} | {button.link}" for button in message.buttons)
	row = Sticky.save(channel, message.text or "", embed, buttons)
	log(by, "sticky message", f"set in {channel.mention}")
	return sticky_data(row)


@router.delete("/utility/{guildid}/sticky/{channelid}")
async def remove_sticky(guildid: int, channelid: int, by: discord.Member = asks(UTILITY, scope=MANAGE_STICKY)) :
	"""Removes the channel's sticky message, and the bot's copy of it."""
	channel = channel_of(by.guild, channelid)
	Sticky.check_channel(by, channel, "remove")
	if StickyTransactions().get(channelid) is None or (row := Sticky.remove(channelid)) is None :
		raise not_found("Sticky message")
	Sticky.delete_copy(channel, row)
	log(by, "sticky message", f"removed from {channel.mention}")
	return {"message" : f"The sticky message in #{channel.name} is removed"}


# == Scheduled locks ==

def schedule_data(row: Schedule, rows: list[Schedule]) -> dict :
	active = LockSchedules.is_active(row, rows)
	return {"id"             : str(row.id), "channel_id" : str(row.channel_id), "lock" : f"{row.lock_time:%H:%M}",
	        "unlock"         : f"{row.unlock_time:%H:%M}", "days" : sorted(LockSchedules.days_of(row)),
	        "lock_message"   : row.lock_message, "unlock_message" : row.unlock_message,
	        "active"         : active,  # False: the module is off, or the server needs premium for this one
	        "now"            : LockSchedules.is_running(row),
	        "next"           : LockSchedules.next_lock(row).isoformat() if active else None}


@router.get("/utility/{guildid}/locks")
async def list_locks(guildid: int, by: discord.Member = asks(UTILITY, scope=LOCK_CHANNELS)) :
	"""The scheduled locks of the channels that this member can lock."""
	rows = LockSchedules.for_guild(by.guild)
	return {"schedules" : [schedule_data(row, rows) for row in rows
	                       if ChannelLocks.may_lock(by, by.guild.get_channel(row.channel_id))],
	        "timezone"  : ServerTime.zone_name(guildid),
	        "limits"    : {"free" : LockSchedules.FREE_LIMIT, "message" : ChannelLocks.MAX_MESSAGE}}


@router.post("/utility/{guildid}/locks", status_code=201)
async def add_lock(guildid: int, new: NewSchedule, by: discord.Member = asks(UTILITY, scope=LOCK_CHANNELS)) :
	"""Locks a channel at set hours. If those are now, it starts right after this answer. `problems` are the channels that
	the bot can't lock, and why; `still_open` is what members can keep doing there."""
	guild = by.guild
	begin, end = ClockTimes.parse_time(new.lock), ClockTimes.parse_time(new.unlock)
	if begin is None or end is None :
		raise Refused("I don't understand that time. Write it like 22:00.")
	target = channel_of(guild, new.channel_id, ANY_CHANNEL)
	ChannelLocks.check_target(by, target)
	await ChannelLocks.check_messages(by, new.lock_message, new.unlock_message)
	row = LockSchedules.add(guild, target, begin, end, new.days, new.lock_message, new.unlock_message)
	log(by, "scheduled lock", f"{target.mention} {LockSchedules.describe(row)}")
	# Locking many channels takes a while, and nobody waits for a web page that long.
	spawn(LockSchedules.apply(guild), "a new scheduled lock")
	problems = failures(Lockdown.problems(guild, [target]), "lock", "I can't")
	return schedule_data(row, LockSchedules.for_guild(guild)) | {
		"problems" : [readable(guild, line.removeprefix("❌ ")) for line in problems], "still_open" : Lockdown.still_open(guild)}


@router.delete("/utility/{guildid}/locks/{scheduleid}")
async def remove_lock(guildid: int, scheduleid: int, by: discord.Member = asks(UTILITY, scope=LOCK_CHANNELS)) :
	"""Removes a scheduled lock. If it keeps the channel locked at this moment, that opens."""
	guild = by.guild
	row = next((row for row in LockSchedules.for_guild(guild) if row.id == scheduleid), None) if scheduleid <= MAX_ID else None
	if row is None :
		raise not_found("Scheduled lock")
	target = guild.get_channel(row.channel_id)
	ChannelLocks.check_target(by, target)
	LockSchedules.remove(guild, row)
	log(by, "scheduled lock", f"removed: {target.mention} {LockSchedules.describe(row)}")
	spawn(LockSchedules.apply(guild), "removing a scheduled lock")
	return {"message" : f"The scheduled lock of #{target.name} is removed"}
