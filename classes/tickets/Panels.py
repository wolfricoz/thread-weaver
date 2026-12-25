"""Ticket panels and types: the rules for staff, and the posted message (section 07, runbook item 07-2).

A panel is a message with a button for each ticket type. A type says who handles the ticket, where its threads go, what
the member fills in and what the ticket opens with. The channel decides the kind of ticket:

- a text channel: a private thread, for the member and the type's staff role;
- a forum: a post, which everyone who can see the forum can read.

/ticket uses these functions, and the dashboard can later. Each takes the staff member who asks (`by`) and raises Refused
with a reason they can act on. The caller checks the "tickets.manage" scope.

problem() says why tickets can't work with a channel and staff role. It's asked when staff set up a type and again each
time a ticket is opened, because permissions change. It also refuses what would let everyone into private tickets. What
Discord allows by itself, staff are told in notes(): members with Manage Threads can open every private thread.
"""
import asyncio
import json
import logging
import weakref

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation import Embeds
from classes.automation.Actions import typed_reply
from classes.automation.common import Refused
from classes.kernel import StaffScopes
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import ticket_setting
from classes.permissions.Roles import safe_name
from classes.roles.RolePanels import PanelError, clean_emoji
from classes.support.PermissionNotice import humanize_permission
from database.database import TicketPanels, TicketTypes
from database.transactions.TicketTransactions import TicketTransactions
from views.tickets.TicketPanel import DEFAULT_TEXT, render

THREAD, FORUM = "thread", "forum"
# Discord allows 25 buttons on a message.
MAX_BUTTONS = 25
MAX_PANELS = 25
MAX_TYPES = 50
MAX_NAME = 40
# Leaves room in the message for what the bot adds: who is needed, and what is kept.
MAX_OPENING = 1000
MAX_QUESTIONS = 5  # Discord's limit for a form
MAX_QUESTION = 100  # what fits next to a form field
OPTIONAL = "(optional)"
SHOWN_ROLES = 8

POST_PERMISSIONS = ["view_channel", "send_messages", "embed_links"]
NEEDED = {
	THREAD : ["view_channel", "send_messages", "create_private_threads", "send_messages_in_threads", "manage_threads",
	          "read_message_history", "embed_links", "attach_files"],
	# In a forum, Discord uses Send Messages as Create Posts.
	FORUM  : ["view_channel", "send_messages", "send_messages_in_threads", "manage_threads", "read_message_history",
	          "embed_links"],
}
Parent = discord.TextChannel | discord.ForumChannel

# One change to a panel's message at a time, so an older version never lands last.
_locks: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()

Embeds.register_use("ticket panels", lambda guild_id, embed_id : TicketTransactions().panels_with_embed(
	guild_id, embed_id))


def name_of(kind: TicketTypes) -> str :
	return f"**{safe_name(kind.name)}**"


def _log(by: discord.Member, text: str) -> None :
	LogRouter.post(by.guild, LogCategory.BOT_SETTINGS, ticket_setting(f"🎫 {by.mention} {text}"))


# == Where tickets can go ==

def mode_of(parent: Parent) -> str :
	return FORUM if isinstance(parent, discord.ForumChannel) else THREAD


def everyone_reads(parent: Parent) -> bool :
	return parent.permissions_for(parent.guild.default_role).view_channel


def forum_tag(forum: discord.ForumChannel, name: str) -> discord.ForumTag | None :
	"""The forum's tag with the type's name, which its tickets get."""
	return discord.utils.find(lambda tag : tag.name.strip().lower() == name.strip().lower(), forum.available_tags)


def problem(parent: Parent | None, role: discord.Role | None, name: str) -> str | None :
	"""Why tickets can't be opened in this channel for this staff role, for staff; None if they can."""
	if parent is None :
		return "The channel for its tickets was deleted. Pick another one."
	if role is None :
		return "Its staff role was deleted. Pick another one."
	if role.is_default() or role.managed :
		return "Pick a staff role you hand out yourself, not @\u200beveryone or one that belongs to a bot."
	mode = mode_of(parent)
	if mode == THREAD and parent.is_news() :
		return "Announcement channels can't have private threads. Pick a normal text channel."
	if mode == FORUM and parent.is_media() :
		return "Pick a normal forum. In a media channel, every post needs a picture or video."
	if missing := check_missing_channel_permissions(parent, NEEDED[mode]) :
		return (f"I need these permissions in {parent.mention}: "
		        f"{', '.join(humanize_permission(permission) for permission in missing)}.")
	if not role.mentionable and not parent.permissions_for(parent.guild.me).mention_everyone :
		return (f"I add staff to a ticket by mentioning **{safe_name(role.name)}**, and I can't. Switch on \"Allow anyone to "
		        f"@mention this role\" for the role, or give me **Mention Everyone** in {parent.mention}.")
	staff = parent.permissions_for(role)
	if not staff.view_channel or not staff.send_messages_in_threads :
		return (f"**{safe_name(role.name)}** needs **View Channel** and **Send Messages in Threads** in {parent.mention}, or "
		        f"staff can't open the tickets.")
	if mode == THREAD and parent.permissions_for(parent.guild.default_role).manage_threads :
		return (f"Everyone has **Manage Threads** in {parent.mention}, so everyone could read every ticket there. Take it "
		        f"away first.")
	if mode == FORUM and parent.flags.require_tag and forum_tag(parent, name) is None :
		return (f"{parent.mention} requires a tag on every post. Make a tag called **{safe_name(name)}** there for these "
		        f"tickets, or stop requiring tags.")
	return None


def problem_of(guild: discord.Guild, kind: TicketTypes) -> str | None :
	return problem(guild.get_channel(kind.parent_id), guild.get_role(kind.staff_role_id), kind.name)


def notes(parent: Parent, role: discord.Role) -> str :
	"""Who else can read these tickets, for the staff member who sets them up."""
	if mode_of(parent) == FORUM :
		return (f"\n⚠️ These tickets are **not private**: {_roles(parent, 'view_channel', None)} can read them in "
		        f"{parent.mention}. Members are told before they open one. For private tickets, pick a text channel.")
	others = _roles(parent, "manage_threads", role)
	text = f"\nThe tickets are private threads for the member and {role.mention}."
	if others :
		text += (f"\n⚠️ On Discord, members with Manage Threads can read every private thread. In {parent.mention} that also goes "
		         f"for: {others}.")
	if not everyone_reads(parent) :
		text += f"\nOnly members who can see {parent.mention} can open one."
	return text


def _roles(parent: Parent, permission: str, leave_out: discord.Role | None) -> str :
	"""The roles that have a permission in this channel, highest first. Only @everyone if everyone has it."""
	everyone = parent.guild.default_role
	if getattr(parent.permissions_for(everyone), permission) :
		return "everyone on the server"
	found = [role.mention for role in reversed(parent.guild.roles) if role not in (everyone, leave_out, *parent.guild.me.roles)
	         and not role.is_bot_managed() and getattr(parent.permissions_for(role), permission)]
	more = f" and {len(found) - SHOWN_ROLES} more" if len(found) > SHOWN_ROLES else ""
	return ", ".join(found[:SHOWN_ROLES]) + more


def check_channel(by: discord.Member, channel_id: int, action: str = "change panels") -> None :
	"""A staff group limited to channels can only work on the panels and ticket types in them."""
	if not StaffScopes.has_scope(by, StaffScopes.MANAGE_TICKETS, by.guild.get_channel(channel_id)) :
		raise Refused(f"You can't {action} in <#{channel_id}>.")


def _check_place(by: discord.Member, parent: Parent | None, role: discord.Role | None, name: str, public: bool) -> None :
	if why := problem(parent, role, name) :
		raise Refused(why)
	if not StaffScopes.has_scope(by, StaffScopes.MANAGE_TICKETS, parent) or not parent.permissions_for(by).view_channel :
		raise Refused(f"You can't set up tickets in {parent.mention}.")
	if mode_of(parent) == FORUM and everyone_reads(parent) and not public :
		raise Refused(f"Everyone on the server can see {parent.mention}, so everyone could read these tickets. For private "
		              f"tickets, pick a text channel. If they are meant to be public, set `public` to True.")


# == Panels ==

def _content(guild: discord.Guild, text: str | None, embed_name: str | None) -> dict :
	"""The panel's columns for what staff typed. Slash command options are one line, so \\n is typed for a new one."""
	reply = typed_reply(guild, (text or "").replace("\\n", "\n"), embed_name or "")
	return {"text" : reply.text, "embed_id" : reply.embed_id}


def create_panel(by: discord.Member, channel: discord.TextChannel, text: str | None, embed_name: str | None) -> TicketPanels :
	check_channel(by, channel.id, "make panels")
	if len(TicketTransactions().panels(by.guild.id)) >= MAX_PANELS :
		raise Refused(f"A server can have {MAX_PANELS} ticket panels. Delete one first.")
	text = text or (None if embed_name else DEFAULT_TEXT)
	panel = TicketTransactions().add_panel(by.guild.id, channel_id=channel.id, **_content(by.guild, text, embed_name))
	_log(by, f"made ticket panel #{panel.id}.")
	return panel


def edit_panel(by: discord.Member, panel: TicketPanels, text: str | None, embed_name: str | None) -> None :
	"""Replaces the text and the embed with what is given: an option that is left out goes."""
	TicketTransactions().update_panel(panel.id, **_content(by.guild, text, embed_name))
	_log(by, f"changed the text of ticket panel #{panel.id}.")


async def post(by: discord.Member, panel: TicketPanels, channel: discord.TextChannel | None = None) -> str :
	"""Posts the panel and removes the message it had before. Returns the reply for staff."""
	guild = by.guild
	channel = channel or guild.get_channel(panel.channel_id)
	if channel is None :
		raise Refused("The panel's channel was deleted. Pick another one with `channel`.")
	if not StaffScopes.has_scope(by, StaffScopes.MANAGE_TICKETS, channel) or not channel.permissions_for(by).send_messages :
		raise Refused(f"You can't post in {channel.mention} yourself, so I won't post there for you.")
	if missing := check_missing_channel_permissions(channel, POST_PERMISSIONS) :
		raise Refused(f"I need these permissions in {channel.mention}: "
		              f"{', '.join(humanize_permission(permission) for permission in missing)}.")
	async with _locks.setdefault(panel.id, asyncio.Lock()) :
		current = TicketTransactions().panel(panel.id)
		if current is None :
			raise Refused("That panel was just deleted.")
		types = TicketTransactions().types(guild.id, panel.id)
		if not types :
			raise Refused("Add a ticket type first with `/ticket type add`.")
		try :
			message = await channel.send(**render(guild, current, types), allowed_mentions=discord.AllowedMentions.none())
		except discord.HTTPException as e :
			raise Refused(_refused(current, e)) from None
		TicketTransactions().update_panel(panel.id, channel_id=channel.id, message_id=message.id)
		removed = await _remove_message(guild, current)
	_log(by, f"posted ticket panel #{panel.id} in {channel.mention}.")
	return f"Posted: {message.jump_url}" + ("" if removed else f"\n{_leftover(current)}")


async def refresh(guild: discord.Guild, panel_id: int | None) -> str :
	"""Draws the posted message again. Returns how that went, for staff."""
	panel = None if panel_id is None else TicketTransactions().panel(panel_id)
	if panel is None :
		return ""
	async with _locks.setdefault(panel_id, asyncio.Lock()) :
		panel, types = TicketTransactions().panel(panel_id), TicketTransactions().types(guild.id, panel_id)
		if panel is None :
			return "The panel was deleted."
		if panel.message_id is None :
			return "The panel isn't posted yet: use `/ticket panel post`." if types else \
				"Add a ticket type with `/ticket type add`, then use `/ticket panel post`."
		channel = guild.get_channel(panel.channel_id)
		message = {"content" : None, "embed" : None, "view" : None, **render(guild, panel, types)}
		try :
			if channel is not None :
				await channel.get_partial_message(panel.message_id).edit(**message)
				return "The posted panel is up to date."
		except discord.NotFound :
			pass
		except discord.HTTPException as e :
			return _refused(panel, e)
		TicketTransactions().update_panel(panel_id, message_id=None)
		return "The posted message is gone. Use `/ticket panel post` to post it again."


async def delete_panel(by: discord.Member, panel: TicketPanels) -> str :
	"""Deletes the panel, its types and its message."""
	for kind in TicketTransactions().types(by.guild.id, panel.id) :
		if not kind.contact :
			_check_unused(kind)
	async with _locks.setdefault(panel.id, asyncio.Lock()) :
		current = TicketTransactions().panel(panel.id) or panel
		TicketTransactions().delete_panel(panel.id)
		removed = await _remove_message(by.guild, current)
	_log(by, f"deleted ticket panel #{panel.id}.")
	return f"Deleted panel #{panel.id} and its ticket types." + ("" if removed else f"\n{_leftover(current)}")


async def _remove_message(guild: discord.Guild, panel: TicketPanels) -> bool :
	"""Removes the panel's message. False if it's still there."""
	channel = guild.get_channel(panel.channel_id)
	if panel.message_id is None or channel is None :
		return True
	try :
		await channel.get_partial_message(panel.message_id).delete()
	except discord.NotFound :
		pass
	except discord.HTTPException as e :
		logging.warning(f"Could not remove the message of ticket panel {panel.id} in {guild.id}: {e}")
		return False
	return True


def link(panel: TicketPanels) -> str :
	return f"https://discord.com/channels/{panel.server_id}/{panel.channel_id}/{panel.message_id}"


def _leftover(panel: TicketPanels) -> str :
	return f"I couldn't remove the old message; please delete it yourself: {link(panel)}"


def _refused(panel: TicketPanels, error: discord.HTTPException) -> str :
	logging.warning(f"Discord refused ticket panel {panel.id} in {panel.server_id}: {error}")
	if isinstance(error, discord.Forbidden) :
		return f"Discord didn't let me post or change the message in <#{panel.channel_id}>. Check my permissions there."
	if error.status == 400 :
		return ("Discord refused the panel's message. That is usually an emoji it doesn't know: pick another one with "
		        "`/ticket type edit`.")
	return "Discord didn't answer, so the posted message may be out of date. Try again in a minute."


# == Types ==

def _name(guild_id: int, name: str, type_id: int | None = None) -> str :
	name = " ".join(name.split())
	if not name or len(name) > MAX_NAME :
		raise Refused(f"The name can be 1 to {MAX_NAME} characters long.")
	same = TicketTransactions().type_by_name(guild_id, name)
	if same is not None and same.id != type_id :
		raise Refused(f"There already is a ticket type called {name_of(same)}.")
	return name


def _emoji(guild: discord.Guild, text: str) -> str :
	try :
		return clean_emoji(guild, text)
	except PanelError as refused :
		raise Refused(str(refused)) from None


def _check_room(guild_id: int, panel: TicketPanels) -> None :
	if len(TicketTransactions().types(guild_id, panel.id)) >= MAX_BUTTONS :
		raise Refused(f"A panel can have {MAX_BUTTONS} ticket types. Make another panel for more.")


def add_type(by: discord.Member, panel: TicketPanels | None, name: str, role: discord.Role, parent: Parent,
             emoji: str | None = None, public: bool = False, contact: bool = False) -> TicketTypes :
	"""Adds a type. With `contact` it's the server's modmail, which can do without a panel (item 07-8)."""
	name = _name(by.guild.id, name)
	_check_place(by, parent, role, name, public)
	if panel is not None :
		_check_room(by.guild.id, panel)
	if len(TicketTransactions().types(by.guild.id)) >= MAX_TYPES :
		raise Refused(f"A server can have {MAX_TYPES} ticket types. Remove one first.")
	kind = TicketTransactions().add_type(
		by.guild.id, panel_id=panel.id if panel else None, name=name, emoji=emoji and _emoji(by.guild, emoji),
		staff_role_id=role.id, mode=mode_of(parent), parent_id=parent.id, contact=contact)
	if kind is None :  # someone else just added it
		raise Refused("There already is a ticket type with that name.")
	_log(by, f"added the ticket type {name_of(kind)}: {role.mention}, in {parent.mention}.")
	return kind


def edit_type(by: discord.Member, kind: TicketTypes, name: str | None = None, role: discord.Role | None = None,
              parent: Parent | None = None, emoji: str | None = None, panel: TicketPanels | None = None,
              public: bool = False) -> TicketTypes :
	"""Changes what is given and leaves the rest. The emoji "none" takes it off."""
	guild, changes = by.guild, {}
	if name is not None :
		changes["name"] = _name(guild.id, name, kind.id)
	if role is not None or parent is not None :
		parent = parent or guild.get_channel(kind.parent_id)
		role = role or guild.get_role(kind.staff_role_id)
		if kind.contact and mode_of(parent) == FORUM :
			raise Refused("Modmail needs private threads, so pick a text channel.")
		# Who already had tickets in a public forum doesn't have to say so again.
		_check_place(by, parent, role, changes.get("name", kind.name), public or kind.parent_id == getattr(parent, "id", None))
		changes |= {"staff_role_id" : role.id, "parent_id" : parent.id, "mode" : mode_of(parent)}
	if emoji is not None :
		changes["emoji"] = None if emoji.strip().lower() == "none" else _emoji(guild, emoji)
	if panel is not None and panel.id != kind.panel_id :
		_check_room(guild.id, panel)
		changes["panel_id"] = panel.id
	if not changes :
		raise Refused("Pick something to change.")
	TicketTransactions().update_type(kind.id, **changes)
	_log(by, f"changed the ticket type {name_of(kind)}.")
	return TicketTransactions().type(kind.id)


def set_form(by: discord.Member, kind: TicketTypes, questions: list[str]) -> int :
	"""Saves the questions; empty ones are left out. Returns how many there are."""
	form = []
	for question in questions[:MAX_QUESTIONS] :
		question = " ".join(question.split())
		required = not question.lower().endswith(OPTIONAL)
		question = question if required else question[:-len(OPTIONAL)].strip()
		if question :
			form.append({"question" : question[:MAX_QUESTION], "required" : required})
	TicketTransactions().update_type(kind.id, form=json.dumps(form))
	_log(by, f"changed the form of the ticket type {name_of(kind)}: {len(form)} question(s).")
	return len(form)


def set_opening(by: discord.Member, kind: TicketTypes, text: str) -> None :
	"""Saves what a ticket opens with; empty for the default text."""
	if len(text) > MAX_OPENING :
		raise Refused(f"The message can be at most {MAX_OPENING} characters; this is {len(text)}.")
	TicketTransactions().update_type(kind.id, opening_message=text.strip() or None)
	_log(by, f"changed the opening message of the ticket type {name_of(kind)}.")


def remove_type(by: discord.Member, kind: TicketTypes) -> None :
	_check_unused(kind)
	TicketTransactions().delete_type(kind.id)
	_log(by, f"removed the ticket type {name_of(kind)}.")


def _check_unused(kind: TicketTypes) -> None :
	"""Open tickets need their type: it says who the staff are."""
	if count := TicketTransactions().count_open(kind.id) :
		raise Refused(f"{name_of(kind)} still has {count} open ticket(s). Close them first.")
