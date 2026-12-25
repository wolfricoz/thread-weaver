"""Role panels for the dashboard (runbook item 11-3): what `/rolepanel` does, through classes/roles/RolePanels.py.

The rules for staff are checked there: a role can only be put on a panel by someone whose highest role is above it, and
a panel with such a role can't be posted or changed by others. A change also redraws the posted message; `message` in the
answer says how that went.
"""
from enum import StrEnum
from typing import Annotated

import discord
from pydantic import Field

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, not_found, readable, role_of, setup_router, text_id
from classes.kernel.Modules import ROLES
from classes.kernel.StaffScopes import ROLE_PANELS
from classes.permissions.Roles import outranks
from classes.roles import RolePanels
from classes.roles.RolePicks import BUTTONS, MODES, NORMAL, STYLES, panel_problem
from database.database import RolePanels as Panel
from database.transactions.RolePanelTransactions import RolePanelTransactions

router = setup_router()

Style = StrEnum("Style", {name.upper() : name for name in STYLES})
Mode = StrEnum("Mode", {name.upper() : name for name in MODES})
Title = Annotated[str, Field(min_length=1, max_length=200)]
Description = Annotated[str, Field(max_length=2000)]
Limit = Annotated[int, Field(ge=1, le=RolePanels.MAX_OPTIONS)]
Short = Annotated[str, Field(min_length=1, max_length=100)]


class NewPanel(Body) :
	"""A new role panel; roles are added to it afterwards."""
	channel_id: Id
	title: Title
	description: Description = ""
	style: Style = Style(BUTTONS)
	mode: Mode = Mode(NORMAL)
	# How many of the roles a member can have; only for the mode "max".
	limit: Limit | None = None
	required_role_id: Id | None = None


class PanelChanges(Body) :
	"""What to change; anything left out stays. A required role of null: everyone can use the panel."""
	title: Title | None = None
	description: Description | None = None
	style: Style | None = None
	mode: Mode | None = None
	limit: Limit | None = None
	required_role_id: Id | None = None


class RoleLook(Body) :
	"""How a role looks on the panel. For a role that is on it already, anything left out stays."""
	label: Annotated[str, Field(min_length=1, max_length=80)] | None = None
	emoji: Short | None = None
	description: Short | None = None
	position: Limit | None = None


class Place(Body) :
	"""Where to post the panel; without a channel, the one it was made for."""
	channel_id: Id | None = None


def as_data(guild: discord.Guild, panel: Panel) -> dict :
	roles = [(option, guild.get_role(option.role_id)) for option in RolePanelTransactions().options(panel.id)]
	return {
		"id"               : str(panel.id),
		"channel_id"       : str(panel.channel_id),
		"message_id"       : text_id(panel.message_id),  # None: it isn't posted
		"title"            : panel.title,
		"description"      : panel.description,
		"style"            : panel.style,
		"mode"             : panel.mode,
		"limit"            : panel.max_roles,
		"required_role_id" : text_id(panel.required_role_id),
		"roles"            : [{"role_id"     : str(option.role_id), "label" : option.label, "emoji" : option.emoji,
		                       "description" : option.description, "position" : option.position,
		                       # Why members can't get it, if they can't.
		                       "problem"     : "this role was deleted" if role is None else
		                       readable(guild, panel_problem(role) or "") or None} for option, role in roles],
	}


def require_panel(by: discord.Member, panelid: int) -> Panel :
	"""Only the server's own panels, in a channel where this member may change them."""
	panel = RolePanelTransactions().get(panelid) if panelid <= MAX_ID else None
	if panel is None or panel.server_id != by.guild.id :
		raise not_found("Panel")
	RolePanels.check_channel(by, panel.channel_id)
	return panel


async def changed(by: discord.Member, panel: Panel) -> dict :
	"""Draws the posted panel again, and answers with the panel as it is now."""
	message = await RolePanels.refresh(by.guild, panel.id)
	return as_data(by.guild, RolePanelTransactions().get(panel.id) or panel) | {"message" : readable(by.guild, message)}


@router.get("/roles/{guildid}/panels")
async def list_panels(guildid: int, by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""The role panels, with the roles on them, and the roles this member can put on one."""
	return {
		"panels"  : [as_data(by.guild, panel) for panel in RolePanelTransactions().for_server(guildid)],
		"styles"  : STYLES,
		"modes"   : MODES,
		"allowed" : [str(role.id) for role in by.guild.roles if panel_problem(role) is None and outranks(by, role)],
		"limits"  : {"panels" : RolePanels.MAX_PANELS, "roles" : RolePanels.MAX_OPTIONS},
	}


@router.post("/roles/{guildid}/panels", status_code=201)
async def create_panel(guildid: int, new: NewPanel, by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""Makes a panel. Add roles to it, then post it."""
	channel, required = channel_of(by.guild, new.channel_id), role_of(by.guild, new.required_role_id)
	RolePanels.check_channel(by, channel.id, "make")
	return as_data(by.guild, RolePanels.create(by, channel, new.title, new.description, new.style.value, new.mode.value,
	                                           new.limit, required))


@router.put("/roles/{guildid}/panels/{panelid}")
async def edit_panel(guildid: int, panelid: int, changes: PanelChanges,
                     by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""Changes the panel's text, style or mode."""
	panel, required = require_panel(by, panelid), role_of(by.guild, changes.required_role_id)
	if "required_role_id" in changes.given() and required is None :
		required = by.guild.default_role
	RolePanels.edit(by, panel, changes.title, changes.description, changes.style and changes.style.value,
	                changes.mode and changes.mode.value, changes.limit, required)
	return await changed(by, panel)


@router.delete("/roles/{guildid}/panels/{panelid}")
async def delete_panel(guildid: int, panelid: int, by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""Deletes the panel and its posted message. Members keep the roles they picked."""
	return {"message" : readable(by.guild, await RolePanels.delete(by, require_panel(by, panelid)))}


@router.post("/roles/{guildid}/panels/{panelid}/post", status_code=201)
async def post_panel(guildid: int, panelid: int, place: Place, by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""Posts the panel, or moves it: the message it had before is removed."""
	panel = require_panel(by, panelid)
	message = await RolePanels.post(by, panel, channel_of(by.guild, place.channel_id))
	return as_data(by.guild, RolePanelTransactions().get(panelid) or panel) | {"message" : readable(by.guild, message)}


@router.put("/roles/{guildid}/panels/{panelid}/roles/{roleid}")
async def put_role(guildid: int, panelid: int, roleid: int, look: RoleLook,
                   by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""Puts a role on the panel, or changes how it looks there."""
	panel = require_panel(by, panelid)
	RolePanels.put_role(by, panel, role_of(by.guild, roleid), look.label, look.emoji, look.description, look.position)
	return await changed(by, panel)


@router.delete("/roles/{guildid}/panels/{panelid}/roles/{roleid}")
async def drop_role(guildid: int, panelid: int, roleid: int, by: discord.Member = asks(ROLES, scope=ROLE_PANELS)) :
	"""Takes a role off the panel, also one that was deleted from the server."""
	panel = require_panel(by, panelid)
	option = next((option for option in RolePanelTransactions().options(panelid) if option.role_id == roleid), None)
	if option is None :
		raise not_found("Role")
	RolePanels.drop_role(by, panel, option)
	return await changed(by, panel)
