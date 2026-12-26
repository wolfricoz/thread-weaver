"""Building role panels: the rules for staff, posting and updating the message (section 05, runbook item 05-2).

/rolepanel uses these functions, and the dashboard can later. Each takes the staff member who asks (`by`) and raises
PanelError with a reason they can act on. The caller checks the "roles.panels" scope.

- A role can be added if RolePicks.panel_problem() has nothing against it and it's below the highest role of whoever adds
  it, as on Discord itself. The owner can add any role the bot can give.
- That also goes for posting a panel and changing how it works: otherwise someone could lift a limit the owner put on a
  role above them, and pick it.
- A panel has one posted message. Every change draws it again; posting it again moves it.
"""
import asyncio
import logging
import unicodedata
import weakref

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.kernel import StaffScopes
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import one_line, role_panel
from classes.permissions.Roles import outranks, safe_name
from classes.roles.RolePicks import MAX, NORMAL, panel_problem
from classes.support.PermissionNotice import humanize_permission
from database.database import RolePanelOptions, RolePanels
from database.transactions.RolePanelTransactions import RolePanelTransactions
from views.roles.RolePanelView import render

# Discord allows 25 buttons or menu lines on a message.
MAX_OPTIONS = 25
MAX_PANELS = 50
POST_PERMISSIONS = ["view_channel", "send_messages", "embed_links"]

# One change to a panel's message at a time, so an older version never lands last.
_locks: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()


class PanelError(Exception) :
	"""Something about a panel that was refused. The message is for the staff member who asked."""


def name_of(panel: RolePanels) -> str :
	return f"**{safe_name(panel.title)}** (#{panel.id})"


# == Rules ==

def check_channel(by: discord.Member, channel_id: int, action: str = "change") -> None :
	"""A staff group limited to channels can only work on the panels in them."""
	if not StaffScopes.has_scope(by, StaffScopes.ROLE_PANELS, by.guild.get_channel(channel_id)) :
		raise PanelError(f"You can't {action} panels in <#{channel_id}>.")


def _check_rank(by: discord.Member, panel: RolePanels) -> None :
	"""Refuses changes to how a panel works if it has a role the member couldn't give themselves."""
	for option in RolePanelTransactions().options(panel.id) :
		role = by.guild.get_role(option.role_id)
		if role is not None and not outranks(by, role) :
			raise PanelError(f"**{safe_name(role.name)}** on this panel is not below your highest role, so you can't post the "
			                 f"panel or change how it works.")


def _mode(mode: str, limit: int | None) -> dict :
	"""The mode's columns, checked."""
	if mode == MAX and limit is None :
		raise PanelError("Say how many roles members can have with `limit`.")
	if mode != MAX and limit is not None :
		raise PanelError("A `limit` only goes with the mode \"Limit\".")
	return {"mode" : mode, "max_roles" : limit}


def _text(text: str) -> str :
	"""Slash command options are one line, so \\n is typed for a new one."""
	return text.replace("\\n", "\n").strip()


def _title(title: str) -> str :
	if not title.strip() :
		raise PanelError("The title can't be empty.")
	return title.strip()


def clean_emoji(guild: discord.Guild, text: str) -> str :
	"""The emoji as Discord takes it on a button. Only this server's own emojis, so the panel doesn't break when another
	server deletes one."""
	emoji = discord.PartialEmoji.from_str(text.strip())
	if emoji.id is not None :
		if guild.get_emoji(emoji.id) is None :
			raise PanelError("Pick a standard emoji, or one of this server's own.")
		return str(emoji)
	# No list of all emojis here; Discord has the last word when the panel is posted.
	kinds = {unicodedata.category(character)[0] for character in emoji.name}
	if not emoji.name or len(emoji.name) > 20 or emoji.name.isascii() or kinds & {"L", "Z"} :
		raise PanelError("That isn't an emoji. Pick one from Discord's emoji menu.")
	return emoji.name


def _log(by: discord.Member, text: str) -> None :
	LogRouter.post(by.guild, LogCategory.BOT_SETTINGS, role_panel(f"🎭 {by.mention} {one_line(text)}"))


# == Building ==

def create(by: discord.Member, channel: discord.TextChannel, title: str, description: str, style: str, mode: str = NORMAL,
           limit: int | None = None, required: discord.Role | None = None) -> RolePanels :
	if len(RolePanelTransactions().for_server(by.guild.id)) >= MAX_PANELS :
		raise PanelError(f"A server can have {MAX_PANELS} role panels. Delete one first.")
	panel = RolePanelTransactions().create(
		by.guild.id, channel_id=channel.id, title=_title(title), description=_text(description), style=style,
		created_by=by.id, required_role_id=None if required is None or required.is_default() else required.id,
		**_mode(mode, limit))
	_log(by, f"made the role panel {name_of(panel)}.")
	return panel


def edit(by: discord.Member, panel: RolePanels, title: str | None = None, description: str | None = None,
         style: str | None = None, mode: str | None = None, limit: int | None = None,
         required: discord.Role | None = None) -> None :
	"""Changes what is given and leaves the rest. @everyone as the required role means none."""
	_check_rank(by, panel)
	changes = {}
	if title is not None :
		changes["title"] = _title(title)
	if description is not None :
		changes["description"] = _text(description)
	if style is not None :
		changes["style"] = style
	if mode is not None or limit is not None :
		new = mode or panel.mode
		changes |= _mode(new, limit if limit is not None or new != MAX else panel.max_roles)
	if required is not None :
		changes["required_role_id"] = None if required.is_default() else required.id
	if not changes :
		raise PanelError("Pick something to change.")
	RolePanelTransactions().update(panel.id, **changes)
	_log(by, f"changed the role panel {name_of(panel)}: {', '.join(changes)}.")


def put_role(by: discord.Member, panel: RolePanels, role: discord.Role, label: str | None = None,
             emoji: str | None = None, description: str | None = None, position: int | None = None) -> bool :
	"""Adds a role, or changes what is given for one that's already there. True if it's new."""
	if why := panel_problem(role) :
		raise PanelError(why)
	if not outranks(by, role) :
		raise PanelError(f"**{safe_name(role.name)}** is not below your highest role, so you can't put it on a panel.")
	options = RolePanelTransactions().options(panel.id)
	new = all(option.role_id != role.id for option in options)
	if new and len(options) >= MAX_OPTIONS :
		raise PanelError(f"A panel can have {MAX_OPTIONS} roles. Make another panel for more.")
	look = {"description" : description and description.strip() or None, "emoji" : emoji and clean_emoji(by.guild, emoji),
	        "label" : label and label.strip() or (role.name[:80] if new else None)}
	RolePanelTransactions().put_option(panel.id, role.id, position,
	                                   **{column : value for column, value in look.items() if value})
	_log(by, f"{'added' if new else 'changed'} {role.mention} on the role panel {name_of(panel)}.")
	return new


def drop_role(by: discord.Member, panel: RolePanels, option: RolePanelOptions) -> None :
	RolePanelTransactions().remove_option(panel.id, option.id)
	_log(by, f"took <@&{option.role_id}> ({safe_name(option.label)}) off the role panel {name_of(panel)}.")


# == The posted message ==

async def post(by: discord.Member, panel: RolePanels, channel: discord.TextChannel | None = None) -> str :
	"""Posts the panel and removes the message it had before. Returns the reply for staff."""
	guild = by.guild
	_check_rank(by, panel)
	channel = channel or guild.get_channel(panel.channel_id)
	if channel is None :
		raise PanelError("The panel's channel was deleted. Pick another one with `channel`.")
	if not StaffScopes.has_scope(by, StaffScopes.ROLE_PANELS, channel) or not channel.permissions_for(by).send_messages :
		raise PanelError(f"You can't post in {channel.mention} yourself, so I won't post there for you.")
	if missing := check_missing_channel_permissions(channel, POST_PERMISSIONS) :
		raise PanelError(f"I need these permissions in {channel.mention}: "
		                 f"{', '.join(humanize_permission(permission) for permission in missing)}.")
	async with _locks.setdefault(panel.id, asyncio.Lock()) :
		current, options = RolePanelTransactions().get(panel.id), RolePanelTransactions().options(panel.id)
		if current is None :
			raise PanelError("That panel was just deleted.")
		if not options :
			raise PanelError("Add a role first with `/rolepanel role add`.")
		embed, view = render(guild, current, options)
		try :
			message = await channel.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
		except discord.HTTPException as e :
			raise PanelError(_refused(current, e)) from None
		RolePanelTransactions().update(panel.id, channel_id=channel.id, message_id=message.id)
		removed = await _remove_message(guild, current)
	_log(by, f"posted the role panel {name_of(panel)} in {channel.mention}.")
	return f"Posted {name_of(panel)}: {message.jump_url}" + ("" if removed else f"\n{_leftover(current)}")


async def refresh(guild: discord.Guild, panel_id: int) -> str :
	"""Draws the posted message again. Returns how that went, for staff."""
	async with _locks.setdefault(panel_id, asyncio.Lock()) :
		panel, options = RolePanelTransactions().get(panel_id), RolePanelTransactions().options(panel_id)
		if panel is None :
			return "The panel was deleted."
		if panel.message_id is None :
			return "It isn't posted yet: use `/rolepanel post`." if options else \
				"Add roles with `/rolepanel role add`, then use `/rolepanel post`."
		channel = guild.get_channel(panel.channel_id)
		embed, view = render(guild, panel, options)
		try :
			if channel is not None :
				await channel.get_partial_message(panel.message_id).edit(embed=embed, view=view)
				return "The posted panel is up to date."
		except discord.NotFound :
			pass
		except discord.HTTPException as e :
			return _refused(panel, e)
		RolePanelTransactions().update(panel_id, message_id=None)
		return "The posted message is gone. Use `/rolepanel post` to post it again."


async def delete(by: discord.Member, panel: RolePanels) -> str :
	"""Deletes the panel and its message. Members keep their roles."""
	async with _locks.setdefault(panel.id, asyncio.Lock()) :
		current = RolePanelTransactions().get(panel.id) or panel
		RolePanelTransactions().delete(panel.id)
		removed = await _remove_message(by.guild, current)
	_log(by, f"deleted the role panel {name_of(panel)}.")
	return f"Deleted {name_of(panel)}. Members keep the roles they have." + ("" if removed else f"\n{_leftover(current)}")


async def _remove_message(guild: discord.Guild, panel: RolePanels) -> bool :
	"""Removes the panel's message. False if it's still there."""
	channel = guild.get_channel(panel.channel_id)
	if panel.message_id is None or channel is None :
		return True
	try :
		await channel.get_partial_message(panel.message_id).delete()
	except discord.NotFound :
		pass
	except discord.HTTPException as e :
		logging.warning(f"Could not remove the message of role panel {panel.id} in {guild.id}: {e}")
		return False
	return True


def _leftover(panel: RolePanels) -> str :
	return (f"I couldn't remove the old message; please delete it yourself: "
	        f"https://discord.com/channels/{panel.server_id}/{panel.channel_id}/{panel.message_id}")


def _refused(panel: RolePanels, error: discord.HTTPException) -> str :
	logging.warning(f"Discord refused role panel {panel.id} in {panel.server_id}: {error}")
	if isinstance(error, discord.Forbidden) :
		return f"Discord didn't let me post or change the message in <#{panel.channel_id}>. Check my permissions there."
	if error.status == 400 :
		return ("Discord refused the panel's message. That is usually an emoji it doesn't know: add that role again with "
		        "another emoji.")
	return "Discord didn't answer, so the posted message may be out of date. Try again in a minute."
