"""Ticket panels, ticket types and modmail for the dashboard (runbook item 11-3): what `/ticket panel`, `/ticket type` and
`/modmail setup` do, through classes/tickets/Panels.py and Modmail.py.

Only the setup. There is no route for tickets, what was said in them, or who is blocked from modmail. A change also redraws
the posted panel; `message` in the answer says how that went. `note` says who else can read the tickets.
"""
from typing import Annotated

import discord
from pydantic import Field, StrictBool

from api.embeds import require_embed
from api.helpers.setup import Body, FORUM, Id, MAX_ID, TEXT, asks, channel_of, not_found, readable, role_of, setup_router, \
	text_id
from classes.kernel.Modules import TICKETS
from classes.kernel.StaffScopes import MANAGE_TICKETS
from classes.tickets import Modmail, Panels
from database.database import TicketPanels, TicketTypes
from database.transactions.TicketTransactions import TicketTransactions

router = setup_router()

Text = Annotated[str, Field(max_length=2000)]
Name = Annotated[str, Field(min_length=1, max_length=Panels.MAX_NAME)]
Emoji = Annotated[str, Field(min_length=1, max_length=100)]
PARENTS = (*TEXT, *FORUM)


class PanelContent(Body) :
	"""What a panel shows above its buttons: a text, a saved embed, or both. Replaced as a whole."""
	text: Text | None = None
	embed_id: Id | None = None


class NewPanel(PanelContent) :
	"""A new panel. Without a text and an embed, it gets the default text."""
	channel_id: Id


class Place(Body) :
	"""Where to post the panel; without a channel, the one it was made for."""
	channel_id: Id | None = None


class Question(Body) :
	"""A question on the form that members fill in."""
	question: Annotated[str, Field(min_length=1, max_length=Panels.MAX_QUESTION)]
	required: StrictBool = True


class TypeChanges(Body) :
	"""What to change; anything left out stays. An emoji of null: none."""
	panel_id: Id | None = None
	name: Name | None = None
	emoji: Emoji | None = None
	staff_role_id: Id | None = None
	# A text channel for private threads, or a forum for posts that others can read.
	channel_id: Id | None = None
	# Must be true for a forum that everyone on the server can see.
	public: StrictBool = False
	questions: Annotated[list[Question], Field(max_length=Panels.MAX_QUESTIONS)] | None = None
	# What a ticket opens with; empty for the default text.
	opening_message: Annotated[str, Field(max_length=Panels.MAX_OPENING)] | None = None


class NewType(TypeChanges) :
	"""A new ticket type."""
	panel_id: Id
	name: Name
	staff_role_id: Id
	channel_id: Id


class ModmailChanges(Body) :
	"""What to change; anything left out stays. The role and the channel are needed to switch modmail on."""
	staff_role_id: Id | None = None
	channel_id: Id | None = None
	anonymous: StrictBool | None = None
	# Also puts a Contact staff button on this panel.
	panel_id: Id | None = None


def type_data(guild: discord.Guild, kind: TicketTypes) -> dict :
	return {
		"id"              : str(kind.id),
		"panel_id"        : text_id(kind.panel_id),
		"name"            : kind.name,
		"emoji"           : kind.emoji,
		"staff_role_id"   : str(kind.staff_role_id),
		"channel_id"      : str(kind.parent_id),
		"private"         : kind.mode == Panels.THREAD,
		"questions"       : [{"question" : question, "required" : required} for question, required in kind.questions],
		"opening_message" : kind.opening_message,
		"modmail"         : kind.contact,
		# Why members can't open these tickets, if they can't.
		"problem"         : readable(guild, Panels.problem_of(guild, kind) or "") or None,
	}


def panel_data(guild: discord.Guild, panel: TicketPanels) -> dict :
	return {"id"         : str(panel.id), "channel_id" : str(panel.channel_id), "message_id" : text_id(panel.message_id),
	        "text"       : panel.text, "embed_id" : text_id(panel.embed_id),
	        "types"      : [type_data(guild, kind) for kind in TicketTransactions().types(guild.id, panel.id)]}


def require_panel(by: discord.Member, panelid: int | None) -> TicketPanels | None :
	"""The server's own panel, in a channel where this member may change it. None for no ID."""
	if panelid is None :
		return None
	panel = TicketTransactions().panel(panelid) if panelid <= MAX_ID else None
	if panel is None or panel.server_id != by.guild.id :
		raise not_found("Panel")
	Panels.check_channel(by, panel.channel_id)
	return panel


def require_type(by: discord.Member, typeid: int) -> TicketTypes :
	kind = TicketTransactions().type(typeid) if typeid <= MAX_ID else None
	if kind is None or kind.server_id != by.guild.id :
		raise not_found("Ticket type")
	Panels.check_channel(by, kind.parent_id, "change ticket types")
	return kind


def embed_name(guildid: int, content: PanelContent) -> str | None :
	return None if content.embed_id is None else require_embed(guildid, content.embed_id).name


def note(guild: discord.Guild, kind: TicketTypes) -> str :
	parent, role = guild.get_channel(kind.parent_id), guild.get_role(kind.staff_role_id)
	return readable(guild, Panels.notes(parent, role).strip()) if parent and role else ""


def save_texts(by: discord.Member, kind: TicketTypes, changes: TypeChanges) -> TicketTypes :
	"""The form and the opening message, which the commands ask for in a form of their own."""
	if changes.questions is not None :
		Panels.set_form(by, kind, [question.question + ("" if question.required else f" {Panels.OPTIONAL}")
		                           for question in changes.questions])
	if changes.opening_message is not None :
		Panels.set_opening(by, kind, changes.opening_message)
	return TicketTransactions().type(kind.id)


@router.get("/tickets/{guildid}")
async def get_tickets(guildid: int, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""The ticket panels with their types, the types without a panel, and modmail."""
	guild, modmail = by.guild, Modmail.contact_type(guildid)
	return {
		"panels"        : [panel_data(guild, panel) for panel in TicketTransactions().panels(guildid)],
		"without_panel" : [type_data(guild, kind) for kind in TicketTransactions().types(guildid) if kind.panel_id is None],
		"modmail"       : {"enabled" : modmail is not None, "type_id" : text_id(modmail.id if modmail else None),
		                   "anonymous" : Modmail.is_anonymous(guildid)},
		"limits"        : {"panels" : Panels.MAX_PANELS, "types" : Panels.MAX_TYPES, "types_per_panel" : Panels.MAX_BUTTONS,
		                   "questions" : Panels.MAX_QUESTIONS, "question" : Panels.MAX_QUESTION,
		                   "opening_message" : Panels.MAX_OPENING},
	}


# == Panels ==

@router.post("/tickets/{guildid}/panels", status_code=201)
async def create_panel(guildid: int, new: NewPanel, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Makes a panel. Add ticket types to it, then post it."""
	channel = channel_of(by.guild, new.channel_id)
	return panel_data(by.guild, Panels.create_panel(by, channel, new.text, embed_name(guildid, new)))


@router.put("/tickets/{guildid}/panels/{panelid}")
async def edit_panel(guildid: int, panelid: int, content: PanelContent,
                     by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Replaces the text and the embed: what isn't sent goes."""
	panel = require_panel(by, panelid)
	Panels.edit_panel(by, panel, content.text, embed_name(guildid, content))
	message = await Panels.refresh(by.guild, panelid)
	return panel_data(by.guild, TicketTransactions().panel(panelid) or panel) | {"message" : readable(by.guild, message)}


@router.delete("/tickets/{guildid}/panels/{panelid}")
async def delete_panel(guildid: int, panelid: int, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Deletes the panel, its posted message and its ticket types. Not while it has open tickets."""
	return {"message" : readable(by.guild, await Panels.delete_panel(by, require_panel(by, panelid)))}


@router.post("/tickets/{guildid}/panels/{panelid}/post", status_code=201)
async def post_panel(guildid: int, panelid: int, place: Place, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Posts the panel, or moves it: the message it had before is removed."""
	panel = require_panel(by, panelid)
	message = await Panels.post(by, panel, channel_of(by.guild, place.channel_id))
	return panel_data(by.guild, TicketTransactions().panel(panelid) or panel) | {"message" : readable(by.guild, message)}


# == Types ==

@router.post("/tickets/{guildid}/types", status_code=201)
async def add_type(guildid: int, new: NewType, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Adds a kind of ticket to a panel."""
	guild, panel = by.guild, require_panel(by, new.panel_id)
	kind = Panels.add_type(by, panel, new.name, role_of(guild, new.staff_role_id), channel_of(guild, new.channel_id, PARENTS),
	                       new.emoji, new.public)
	kind = save_texts(by, kind, new)
	message = await Panels.refresh(guild, panel.id)
	return type_data(guild, kind) | {"message" : readable(guild, message), "note" : note(guild, kind)}


@router.put("/tickets/{guildid}/types/{typeid}")
async def edit_type(guildid: int, typeid: int, changes: TypeChanges,
                    by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Changes a kind of ticket. Tickets that are open already stay where they are."""
	guild, before, given = by.guild, require_type(by, typeid), changes.given()
	panel, role = require_panel(by, changes.panel_id), role_of(guild, changes.staff_role_id)
	parent = channel_of(guild, changes.channel_id, PARENTS)
	emoji = "none" if "emoji" in given and changes.emoji is None else changes.emoji
	kind = before
	# Without any of these, edit_type() says that there's nothing to change.
	if any(value is not None for value in (changes.name, role, parent, emoji, panel)) or not set(given) & {
		"questions", "opening_message"} :
		kind = Panels.edit_type(by, before, changes.name, role, parent, emoji, panel, changes.public)
	kind = save_texts(by, kind, changes)
	if before.panel_id != kind.panel_id :
		await Panels.refresh(guild, before.panel_id)
	message = await Panels.refresh(guild, kind.panel_id)
	return type_data(guild, kind) | {"message" : readable(guild, message), "note" : note(guild, kind)}


@router.delete("/tickets/{guildid}/types/{typeid}")
async def remove_type(guildid: int, typeid: int, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Takes a kind of ticket away. Not while it has open tickets."""
	kind = require_type(by, typeid)
	Panels.remove_type(by, kind)
	return {"message" : readable(by.guild, await Panels.refresh(by.guild, kind.panel_id)) or f"{kind.name} removed"}


# == Modmail ==

@router.put("/tickets/{guildid}/modmail")
async def set_up_modmail(guildid: int, changes: ModmailChanges, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Switches modmail on, or changes it. Its name, button, form and first message are those of its ticket type."""
	guild = by.guild
	kind, message = await Modmail.set_up_with_panel(
		by, role_of(guild, changes.staff_role_id), channel_of(guild, changes.channel_id), changes.anonymous,
		require_panel(by, changes.panel_id))
	return {"enabled" : True, "anonymous" : Modmail.is_anonymous(guildid), "type" : type_data(guild, kind),
	        "message" : readable(guild, message), "note" : note(guild, kind)}


@router.delete("/tickets/{guildid}/modmail")
async def switch_modmail_off(guildid: int, by: discord.Member = asks(TICKETS, scope=MANAGE_TICKETS)) :
	"""Members can no longer reach staff by DM. Not while there are open conversations. Blocks are kept."""
	return {"message" : readable(by.guild, f"Modmail is off. {await Modmail.switch_off(by)}".strip())}
