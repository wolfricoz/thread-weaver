"""Staff mode for the dashboard (runbook items 17-1 and 11-3): what `/staffmode setup` and the other commands of the owner
set up, through classes/staffmode/Setup.py.

Everything here is for the server owner only, also reading: it shows who can approve, and how much someone can delete before
they are stopped. Asking for staff mode, approving, ending it, and `/staffmode delete` and `undo` act at once instead of
setting something up: they stay in Discord and have no route. Who is or was in staff mode isn't shown either.

The list of approvers is one of the few places where these routes return member IDs, and it holds IDs only.
"""
from typing import Annotated, Literal

import discord
from pydantic import Field, StrictBool

from api.helpers.setup import ANY_CHANNEL, Body, Id, MAX_ID, asks, channel_of, member_of, not_found, readable, \
	role_of, setup_router, text_id, text_ids
from classes.automation.common import Refused
from classes.kernel.Modules import SAFETY
from classes.permissions import Overrides
from classes.staffmode import Protected, Role, Settings, Setup

router = setup_router()


class StaffModeSettings(Body) :
	"""What to change; anything left out stays. A channel or approver role of null: none."""
	enabled: StrictBool | None = None
	channel_id: Id | None = None
	approval: StrictBool | None = None
	approver_role_id: Id | None = None
	# It can only go up.
	waiting_hours: Annotated[int, Field(ge=Settings.MIN_WAITING, le=Settings.MAX_WAITING)] | None = None
	cap: Annotated[int, Field(ge=1, le=Settings.MAX_CAP)] | None = None
	cap_minutes: Annotated[int, Field(ge=Settings.MIN_WINDOW, le=Settings.MAX_WINDOW)] | None = None
	max_minutes: Literal[15, 60, 240] | None = None
	# One of permission_choices.
	permissions: Annotated[str, Field(min_length=1, max_length=100)] | None = None
	strict: StrictBool | None = None


class Requester(Body) :
	"""A staff role whose members may ask for staff mode."""
	role_id: Id


class Approver(Body) :
	"""A member who can approve staff mode without a waiting period."""
	member_id: Id


class ProtectedChannel(Body) :
	"""A channel, or a category with every channel in it, that staff mode can't touch."""
	channel_id: Id


def as_data(guild: discord.Guild) -> dict :
	channel, why = Settings.channel(guild), Role.problem(guild)
	return {
		"enabled"            : Settings.is_on(guild.id),
		"requester_role_ids" : text_ids(sorted(Settings.requesters(guild.id))),
		"channel_id"         : text_id(channel.id if channel else None),
		"approval"           : Settings.needs_approval(guild.id),
		"approver_ids"       : text_ids(sorted(Settings.approvers(guild.id))),
		"approver_role_id"   : text_id(Settings.approver_role(guild.id)),
		"waiting_hours"      : Settings.waiting_hours(guild.id),
		"cap"                : Settings.cap(guild.id),
		"cap_minutes"        : int(Settings.window(guild.id).total_seconds() // 60),
		"max_minutes"        : Settings.maximum(guild.id),
		"permissions"        : Overrides.names_of(Settings.permissions(guild.id).value),
		"permission_choices" : Setup.templates(guild.id),
		"strict"             : Settings.strict_chosen(guild.id),
		"protected_ids"      : text_ids(channel.id for channel in Protected.picked(guild)),
		"role_id"            : text_id(Settings.role_id(guild.id)),
		# Why nobody can get the role now, or null.
		"problem"            : readable(guild, why) if why else None,
	}


@router.get("/staffmode/{guildid}")
async def get_staff_mode(guildid: int, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: everything that is set for staff mode."""
	return as_data(by.guild)


@router.put("/staffmode/{guildid}")
async def change_staff_mode(guildid: int, changes: StaffModeSettings, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: changes the settings, and switches staff mode on or off as the last thing."""
	given = {name : value for name, value in changes.given().items()
	         if value is not None or name in ("channel_id", "approver_role_id")}
	if not given :
		raise Refused("Fill in at least one option.")
	if "cap_minutes" in given and "cap" not in given :
		given["cap"] = Settings.cap(guildid)
	if "channel_id" in given :
		Setup.set_channel(by, channel_of(by.guild, changes.channel_id))
	if "approver_role_id" in given :
		Setup.set_approver_role(by, role_of(by.guild, changes.approver_role_id))
	if "waiting_hours" in given and changes.waiting_hours != Settings.waiting_hours(guildid) :
		Setup.set_waiting(by, changes.waiting_hours)
	if "approval" in given :
		Setup.set_approval(by, changes.approval)
	if "cap" in given :
		Setup.set_cap(by, given["cap"], changes.cap_minutes)
	if "max_minutes" in given :
		Setup.set_maximum(by, changes.max_minutes)
	if "permissions" in given :
		await Setup.set_permissions(by, changes.permissions)
	if "strict" in given :
		await Setup.set_strict(by, changes.strict)
	if "enabled" in given :
		await Setup.switch(by, changes.enabled)
	return as_data(by.guild)


@router.post("/staffmode/{guildid}/requesters", status_code=201)
async def add_requester(guildid: int, new: Requester, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: lets members with a role ask for staff mode."""
	Setup.add_requester(by, role_of(by.guild, new.role_id))
	return as_data(by.guild)


@router.delete("/staffmode/{guildid}/requesters/{roleid}")
async def remove_requester(guildid: int, roleid: int, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: the opposite, also for a role that was deleted."""
	if roleid not in Settings.requesters(guildid) :
		raise not_found("Role")
	Setup.remove_requester(by, roleid)
	return as_data(by.guild)


@router.post("/staffmode/{guildid}/approvers", status_code=201)
async def add_approver(guildid: int, new: Approver, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: names a member who can approve staff mode."""
	Setup.add_approver(by, await member_of(by.guild, new.member_id))
	return as_data(by.guild)


@router.delete("/staffmode/{guildid}/approvers/{memberid}")
async def remove_approver(guildid: int, memberid: int, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: takes someone off that list, also when they left."""
	if memberid > MAX_ID or memberid not in Settings.approvers(guildid) :
		raise not_found("Approver")
	Setup.remove_approver(by, memberid)
	return as_data(by.guild)


@router.post("/staffmode/{guildid}/protected", status_code=201)
async def protect(guildid: int, new: ProtectedChannel, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: protects a channel or category from staff mode."""
	await Setup.protect(by, channel_of(by.guild, new.channel_id, ANY_CHANNEL))
	return as_data(by.guild)


@router.delete("/staffmode/{guildid}/protected/{channelid}")
async def unprotect(guildid: int, channelid: int, by: discord.Member = asks(SAFETY, owner=True)) :
	"""Owner only: takes the protection off. Refused for a channel that is protected through its category."""
	channel = channel_of(by.guild, channelid, ANY_CHANNEL)
	if channel not in Protected.channels(by.guild) :
		raise not_found("Protected channel")
	await Setup.unprotect(by, channel)
	return as_data(by.guild)
