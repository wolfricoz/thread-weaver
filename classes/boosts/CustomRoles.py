"""A role of their own for each member who boosts: they pick the name, colour and icon (section 16, runbook item 16-4).

An option that is off by default: every booster gets a role, and Discord allows 250 on a server. Normally boosters pick a
ready-made role (ReadyRoles.py). Staff switch it on with /boost setup, and pick an anchor role there. Members use
/boostrole set and /boostrole remove (modules/BoostRole.py). save() and remove() talk to Discord, so they run in the queue,
one at a time.

- The role has no permissions, isn't shown separately and can't be pinged by everyone. Every edit takes permissions off
  again that somebody gave it by hand, and it can't get a staff group.
- It goes just below the anchor. new_positions() only says where our roles go: the others keep their order.
- The name goes through the server's automod word rules. It may not look like a staff role or copy another role's name.
- What the icon shows can't be checked, so every change is in the moderation log. The image itself isn't stored.
- One change per EDIT_EVERY for each member, because Discord limits role edits.
- When the boost ends or the member leaves, a timed action deletes the role after Perks.GRACE, also while the module is
  off. Boosting again cancels it. Like the perks, it can run early: it asks Discord whether the member boosts.
- Staff can delete a role by hand. The booster can then make a new one.
- When staff switch this off, roles that exist stay until the boost ends or the booster removes them. Nobody can change
  them any more: that would let them go on with what staff just stopped.
- A role of their own or one from the list, never both. Making one takes off the role from the list (_wear()).
- /gdpr removal deletes the role at once, also while the member boosts: they chose its name (forget_member()).

anchor_problems(guild) says in full sentences what is wrong with the setup, for /boost setup and the permission check
(11-2).
"""
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

import discord

from classes.automation.common import Refused, log_change_by
from classes.automod import Engine
from classes.automod.rules.text import clean
from classes.boosts import ReadyRoles
from classes.boosts.Perks import GRACE, MAX_TRIES, RETRY
from classes.kernel import Scheduler, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.Scheduler import Action
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import booster_role_changed, booster_role_problem
from classes.permissions.Dangerous import dangerous_in
from classes.permissions.Roles import cannot_give, outranks, safe_name
from classes.staffmode.Settings import reserved
from database.database import BoosterRoles
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions
from project.data import BOT_NAME
from resources.configs.ConfigMapping import ConfigMapping

KIND = "delete_booster_role"
EDIT_EVERY = timedelta(minutes=10)
MAX_NAME = 50
# Discord allows 250 roles on a server. The last ones are for the server's own staff.
MAX_SERVER_ROLES, KEEP_FREE = 250, 10
# Discord's limit for a role icon.
MAX_ICON = 256 * 1024
ICON_LEVEL = 2
NOT_GIVEN = "⚠️ I couldn't give you the role. Ask the server's staff for it."
# Names that would look like staff or like a ping, on every server.
RESERVED = {"admin", "administrator", "mod", "moderator", "staff", "owner", "everyone", "here"}
_COLOUR = re.compile(r"#?([0-9a-f]{6})", re.IGNORECASE)
# These two are invisible, but emoji are built with them.
_EMOJI_PARTS = "\u200d\ufe0f"

# (server, member) -> their last change. A role that was removed has no row to remember it.
_changed: dict[tuple[int, int], datetime] = {}
# Server -> the problem staff were last told about, so they don't hear it again for every booster who tries.
_told: dict[int, str] = {}


def reset() -> None :
	"""Forgets who changed their role when. For tests."""
	_changed.clear()
	_told.clear()


def _now() -> datetime :
	return datetime.now(timezone.utc)


# == The switch and the anchor ==

def is_on(guild_id: int) -> bool :
	"""Whether boosters can make a role of their own here."""
	return ConfigData().get_toggle(guild_id, ConfigMapping.BOOST_OWN_ROLES)


def set_on(by: discord.Member, on: bool) -> None :
	"""Switches boosters' own roles on or off. Roles that exist stay."""
	guild = by.guild
	if on == is_on(guild.id) :
		return
	_told.pop(guild.id, None)
	ConfigData().add_key(guild.id, ConfigMapping.BOOST_OWN_ROLES, "ENABLED" if on else "DISABLED", overwrite=True)
	log_change_by(guild, by, ConfigMapping.BOOST_OWN_ROLES, "on" if on else "off")


def existing(guild: discord.Guild) -> int :
	"""How many boosters have a role of their own now."""
	return sum(guild.get_role(row.role_id) is not None for row in BoosterRoleTransactions().for_server(guild.id))


def anchor_id(guild_id: int) -> int | None :
	value = str(ConfigData().get_guild(guild_id).get(ConfigMapping.BOOST_ROLE_ANCHOR) or "")
	return int(value) if value.isdecimal() else None


def anchor(guild: discord.Guild) -> discord.Role | None :
	"""The role that the booster roles go under, or None if there is none (any more)."""
	return guild.get_role(anchor_id(guild.id) or 0)


def set_anchor(by: discord.Member, role: discord.Role | None) -> None :
	"""Picks the anchor, and moves the roles that boosters already have under it. None: nobody can make or change a
	role until there is a new one. Raises Refused."""
	guild = by.guild
	_told.pop(guild.id, None)
	if role is None :
		ConfigData().remove_key(guild.id, ConfigMapping.BOOST_ROLE_ANCHOR)
		return
	if role.is_default() :
		raise Refused("Nothing can go below @\u200beveryone. Pick another role.")
	if not outranks(by, role) :
		raise Refused(f"**{safe_name(role.name)}** is not below your highest role, so you can't pick it.")
	if why := _blocked(guild, role) :
		raise Refused(why)
	ConfigData().add_key(guild.id, ConfigMapping.BOOST_ROLE_ANCHOR, role.id, overwrite=True)
	if own := {row.role_id for row in BoosterRoleTransactions().for_server(guild.id)} :
		Queue().add(_move_all(guild, own), priority=0)


def _blocked(guild: discord.Guild, role: discord.Role) -> str | None :
	"""Why the bot can't put roles below this one, or None."""
	if not guild.me.guild_permissions.manage_roles :
		return f"{BOT_NAME} needs the **Manage Roles** permission to make roles for boosters."
	if role >= guild.me.top_role :
		return (f"**{safe_name(role.name)}**, the role that booster roles go under, is not below {BOT_NAME}'s highest "
		        f"role. Drag **{safe_name(guild.me.top_role.name)}** above it in **Server Settings → Roles**.")
	return None


def blocker(guild: discord.Guild) -> str | None :
	"""Why boosters can't make a role although staff switched it on, for staff. None if they can."""
	if anchor_id(guild.id) is None :
		return "Boosters can't make their own role yet: pick the role that these go under with `/boost setup`."
	role = anchor(guild)
	if role is None :
		return "The role that booster roles go under was deleted. Pick another one with `/boost setup`."
	return _blocked(guild, role)


def anchor_problems(guild: discord.Guild) -> list[str] :
	"""What is wrong with the setup of the booster roles, in sentences for staff. Empty if nothing is, or if staff
	don't use them."""
	if not is_on(guild.id) :
		return []
	if why := blocker(guild) :
		return [why]
	above = anchor(guild)
	lower = [role for role in _moderating_roles(guild) if role < above]
	if not lower :
		return []
	names = ", ".join(f"**{safe_name(role.name)}**" for role in lower[:5]) + (" and more" if len(lower) > 5 else "")
	return [f"Booster roles are above {names}, so Discord won't let those staff members time out or kick boosters who "
	        f"made a role. Pick a role below your staff roles."]


def _has_group(guild: discord.Guild) -> set[int] :
	return {group.role_id for group in StaffScopes.groups(guild.id)}


def _moderating_roles(guild: discord.Guild) -> list[discord.Role] :
	"""The roles people get to act against members, highest first."""
	groups = _has_group(guild)
	return sorted((role for role in guild.roles if not role.is_default() and not role.managed and (
			role.id in groups or role.permissions.moderate_members or role.permissions.kick_members
			or role.permissions.ban_members)), reverse=True)


# == What a booster picks ==

def _flat(text: str) -> str :
	"""A name the way people read it: no capitals, styled letters, hidden characters or decoration."""
	readable = clean(text).casefold().strip()
	return " ".join(re.sub(r"[\W_]+", " ", readable).split()) or readable


def clean_name(guild: discord.Guild, typed: str, own_role_id: int | None = None) -> str :
	"""The name as the role gets it. Raises Refused if it isn't allowed. A name the role already has always is."""
	name = "".join(c for c in typed if c in _EMOJI_PARTS or (clean(c) and unicodedata.category(c) not in ("Cc", "Cs")) or c.isspace())
	name = " ".join(name.split())
	own = guild.get_role(own_role_id or 0)
	if own is not None and own.name == name :
		return name
	if not clean(name).strip() :
		raise Refused("Give your role a name that people can see.")
	if len(name) > MAX_NAME :
		raise Refused(f"The name can be at most {MAX_NAME} characters; this is {len(name)}.")
	if why := Engine.word_problem(guild.id, name) :
		raise Refused(f"You can't use that name. {why}")
	flat, groups = _flat(name), _has_group(guild)
	if flat in RESERVED or flat.removesuffix("s") in RESERVED :
		raise Refused("That name looks like a staff role. Pick another one.")
	boosters = {row.role_id for row in BoosterRoleTransactions().for_server(guild.id)}
	for role in guild.roles :
		if role.id in boosters :
			continue
		theirs = _flat(role.name)
		if theirs == flat :
			raise Refused("This server already has a role with that name. Pick another one.")
		staff = not role.is_default() and (role.id in groups or dangerous_in(role.permissions) or reserved(role))
		if staff and len(theirs) > 2 and f" {theirs} " in f" {flat} " :
			raise Refused("That name looks like one of this server's staff roles. Pick another one.")
	return name


def parse_colour(typed: str) -> int :
	"""A colour such as #ff8800, or 0 for "none". Raises Refused."""
	if typed.strip().lower() == "none" :
		return 0
	match = _COLOUR.fullmatch(typed.strip())
	if match is None :
		raise Refused("Type the colour like `#ff8800`, or `none` for no colour.")
	return int(match[1], 16) or 1  # to Discord, pure black means no colour


async def read_icon(guild: discord.Guild, file: discord.Attachment) -> bytes :
	"""The image, after checking that Discord will take it as an icon. Raises Refused."""
	if "ROLE_ICONS" not in guild.features :
		raise Refused(f"This server can't have role icons yet: it needs boost level {ICON_LEVEL}, and it has level "
		              f"{guild.premium_tier}. You can leave the icon out.")
	if file.size > MAX_ICON :
		raise Refused(f"The icon can be at most {MAX_ICON // 1024} KB; this one is {file.size / 1024:,.0f} KB.")
	try :
		data = await file.read()
	except discord.HTTPException :
		raise Refused("I couldn't read that image. Try again.") from None
	# By its content: the name and type of the file are whatever the member's device says.
	if not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")) :
		raise Refused("The icon must be a PNG or JPEG image.")
	return data


# == Making and changing ==

def refusal(member: discord.Member) -> str | None :
	"""Why this member can't make or change a role now, or None."""
	guild = member.guild
	row = BoosterRoleTransactions().get(guild.id, member.id)
	if not is_on(guild.id) :  # first: nobody should start to boost for something this server doesn't have
		return _switched_off(guild, row is not None)
	if member.premium_since is None :
		return "Only members who boost this server can have a role of their own."
	if why := blocker(guild) :
		_tell_staff(guild, why)
		return "This doesn't work right now. I told the server's staff what to fix."
	changed = [moment for moment in (row and row.updated_at, _changed.get((guild.id, member.id))) if moment]
	if changed and (again := max(changed) + EDIT_EVERY) > _now() :
		return f"You can change your role once every 10 minutes. Try again {discord.utils.format_dt(again, 'R')}."
	return None


def _switched_off(guild: discord.Guild, has_one: bool) -> str :
	ready = bool(ReadyRoles.roles(guild))
	if has_one :
		return ("This server no longer lets boosters make or change their own role. Yours stays until your boost ends, or "
		        "until you delete it with `/boostrole remove`." + (" Then you can pick one with `/boostrole choose`." if ready else ""))
	if ready :
		return "This server uses ready-made roles for boosters. Pick one with `/boostrole choose`."
	return "This server doesn't offer roles for boosters."


def _tell_staff(guild: discord.Guild, problem: str) -> None :
	if _told.get(guild.id) != problem :
		_told[guild.id] = problem
		LogRouter.post(guild, LogCategory.MODERATION, booster_role_problem(problem))


def _own_role(guild: discord.Guild, member_id: int) -> discord.Role | None :
	row = BoosterRoleTransactions().get(guild.id, member_id)
	return guild.get_role(row.role_id) if row else None


async def save(member: discord.Member, name: str | None = None, colour: int | None = None, icon: bytes | None = None,
               no_icon: bool = False) -> str :
	"""Makes the member's role, or changes what is given. Returns the answer for them. Raises Refused. The checks are
	done here again: things can have changed while this waited in the queue."""
	guild = member.guild
	member = guild.get_member(member.id)
	if member is None :
		raise Refused("You're no longer in this server.")
	if why := refusal(member) :
		raise Refused(why)
	role = _own_role(guild, member.id)
	if name is not None :
		name = clean_name(guild, name, role.id if role else None)
	reason = f"Booster role of {member} ({member.id})"
	try :
		if role is None :
			role = await _create(member, name, colour, icon, reason)
			answer = "Your role is ready: {}."
		else :
			await _edit(role, name, colour, icon, no_icon, reason)
			BoosterRoleTransactions().save(guild.id, member.id, role.id)
			answer = "Your role is changed: {}."
	except discord.Forbidden :
		_tell_staff(guild, "Discord didn't let me make or change a booster's role. Check that I have **Manage Roles**.")
		raise Refused("Discord didn't let me do that. I told the server's staff.") from None
	except discord.HTTPException as e :
		logging.warning(f"Booster role in {guild.id}: {e.status} {e.code}")
		raise Refused("Discord didn't accept that." + (" Try another image." if icon else " Try again later.")) from None
	_remember(guild.id, member.id)
	LogRouter.post(guild, LogCategory.MODERATION, booster_role_changed(member, role.id, name or role.name, icon is not None))
	notes = [await _put_below(guild, role), await _wear(member, role)]
	return "\n".join([answer.format(role.mention), *(note for note in notes if note)])


async def _create(member: discord.Member, name: str | None, colour: int | None, icon: bytes | None,
                  reason: str) -> discord.Role :
	guild = member.guild
	if name is None :
		raise Refused("You don't have a role yet. Fill in `name` to make one.")
	if len(guild.roles) >= MAX_SERVER_ROLES - KEEP_FREE :
		_tell_staff(guild, f"This server has {len(guild.roles)} roles and Discord allows {MAX_SERVER_ROLES}, so boosters "
		                   f"can't make new ones. Delete roles you don't use.")
		raise Refused(f"This server has almost as many roles as Discord allows ({MAX_SERVER_ROLES}), so I can't make a new "
		              f"one. I told the server's staff.")
	role = await guild.create_role(name=name, permissions=discord.Permissions.none(), colour=colour or 0, hoist=False,
	                               mentionable=False, reason=reason, **({"display_icon" : icon} if icon else {}))
	try :
		BoosterRoleTransactions().save(guild.id, member.id, role.id)
	except Exception :
		await role.delete(reason="It couldn't be saved")  # or nobody would ever delete it
		raise
	return role


async def _edit(role: discord.Role, name: str | None, colour: int | None, icon: bytes | None, no_icon: bool,
                reason: str) -> None :
	if why := cannot_give(role) :
		_tell_staff(role.guild, why)
		raise Refused("I can't change your role any more. I told the server's staff what to fix.")
	changes = {"permissions" : discord.Permissions.none(), "hoist" : False, "mentionable" : False}
	if name is not None :
		changes["name"] = name
	if colour is not None :
		changes["colour"] = colour
	if icon is not None or no_icon :
		changes["display_icon"] = icon
	await role.edit(**changes, reason=reason)


def _remember(guild_id: int, member_id: int) -> None :
	now = _now()
	for key in [key for key, moment in _changed.items() if moment + EDIT_EVERY < now] :
		del _changed[key]
	_changed[(guild_id, member_id)] = now


async def _wear(member: discord.Member, role: discord.Role) -> str | None :
	"""Gives the member their role instead of the one they picked from the list. Returns what else they should know."""
	try :
		had = await ReadyRoles.drop(member)
	except Refused as refused :
		return f"⚠️ {refused} You can't have both, so I didn't give you your own role."
	except discord.HTTPException as e :
		logging.warning(f"Booster role {role.id} in {member.guild.id} couldn't be given: {e.status}")
		return NOT_GIVEN
	return await _give(member, role) or (f"It replaces {', '.join(r.mention for r in had)}." if had else None)


async def _give(member: discord.Member, role: discord.Role) -> str | None :
	"""Gives the member their role. Returns what went wrong, for them."""
	if role in member.roles :
		return None
	try :
		await member.add_roles(role, reason="Their booster role")
		return None
	except discord.HTTPException as e :
		logging.warning(f"Booster role {role.id} in {member.guild.id} couldn't be given: {e.status}")
		return NOT_GIVEN


async def remove(member: discord.Member) -> str :
	"""Deletes the member's role for /boostrole remove, or takes off the one from the list. Raises Refused."""
	guild = member.guild
	row = BoosterRoleTransactions().get(guild.id, member.id)
	if row is None :
		return await ReadyRoles.give_back(member)
	if why := await _delete(guild, row.role_id, "Removed by its booster") :
		_tell_staff(guild, why)
		raise Refused("I couldn't delete your role. I told the server's staff what to fix.")
	forget_role(guild.id, row.role_id)
	return "Your role is deleted."


# == Its place ==

def new_positions(roles: list[discord.Role], moving: set[int], anchor_id: int) -> dict[discord.Role, int] :
	"""The positions to send to Discord so that the `moving` roles end up just below the anchor. The other roles keep
	their order. `roles` is every role, lowest first. Empty if nothing has to change."""
	ours = [role for role in roles if role.id in moving and role.id != anchor_id]
	order = [role for role in roles if role not in ours]
	place = next(index for index, role in enumerate(order) if role.id == anchor_id)
	order[place :place] = ours
	if order == roles :
		return {}
	target = order[place + len(ours)]
	changes = {role : index for index, role in enumerate(order) if role.position != index}
	if target.position >= order.index(target) :
		# There is room below the anchor, so leave what is above it alone: the bot may not be allowed to touch that.
		changes = {role : index for role, index in changes.items() if index <= order.index(target)}
	return changes


async def _put_below(guild: discord.Guild, role: discord.Role) -> str | None :
	"""Puts one role just below the anchor, unless only other booster roles are in between. Returns a problem."""
	try :
		roles = sorted(await guild.fetch_roles())  # the bot's own list may still miss the new role
		above, own = anchor(guild), {row.role_id for row in BoosterRoleTransactions().for_server(guild.id)}
		ids = [r.id for r in roles]
		if above is None or above.id not in ids or role.id not in ids :
			return None
		between = ids[ids.index(role.id) :ids.index(above.id)]
		if not between or not own.issuperset(between) :
			await _send_positions(guild, new_positions(roles, {role.id}, above.id))
	except discord.HTTPException as e :
		logging.warning(f"Booster role {role.id} in {guild.id} couldn't be moved: {e.status}")
		return "⚠️ I couldn't put it in the right place in the role list, so its colour may not show."
	return None


async def _move_all(guild: discord.Guild, own: set[int]) -> None :
	"""Staff picked another anchor."""
	above = anchor(guild)
	if above is None or blocker(guild) :
		return
	roles = sorted(await guild.fetch_roles())
	movable = {role.id for role in roles if role.id in own and cannot_give(role) is None}
	await _send_positions(guild, new_positions(roles, movable, above.id))


async def _send_positions(guild: discord.Guild, positions: dict[discord.Role, int]) -> None :
	if positions :
		await guild.edit_role_positions(positions=positions, reason="Booster roles go below the role that staff picked")


# == When the boost starts and ends ==

def on_start(member: discord.Member, new: bool) -> None :
	"""A boost started (Tracking.ON_START). Someone who left and came back in time gets their role back."""
	Scheduler.cancel(member.guild.id, KIND, target_id=member.id)
	if BoosterRoleTransactions().get(member.guild.id, member.id) is not None :
		Queue().add(_give_back(member))


async def _give_back(member: discord.Member) -> None :
	member = member.guild.get_member(member.id)
	role = _own_role(member.guild, member.id) if member is not None else None
	if role is not None :
		await _give(member, role)


def on_end(server_id: int, member_id: int, has_left: bool) -> None :
	"""A boost ended or the member left (Tracking.ON_END)."""
	Scheduler.cancel(server_id, KIND, target_id=member_id)
	if BoosterRoleTransactions().get(server_id, member_id) is not None :
		Scheduler.schedule(server_id, KIND, _now() + GRACE, target_id=member_id)


async def delete_due(bot: discord.Client, action: Action) -> None :
	"""The timed action: deletes the member's role, or the role in its details whoever it was from."""
	guild = bot.get_guild(action.guild_id)
	if guild is None :  # the bot has left it
		return
	if guild.unavailable :
		_try_later(action)
		return
	role_id = action.details.get("role")
	if role_id is None :
		row = BoosterRoleTransactions().get(guild.id, action.target_id)
		if row is None :
			return
		role_id = row.role_id
		try :
			if (await guild.fetch_member(action.target_id)).premium_since is not None :
				return
		except discord.NotFound :
			pass  # they left, and their role goes too
		except discord.HTTPException as e :
			logging.warning(f"Booster role in {guild.id}: trying again later: {e.status}")
			_try_later(action)
			return
	why = await _delete(guild, role_id, "Their boost ended" if action.target_id else "Its booster had their data deleted")
	if why is None :
		BoosterRoleTransactions().delete_role(role_id)
		return
	if "tries" not in action.details :
		LogRouter.post(guild, LogCategory.MODERATION, booster_role_problem(f"I couldn't delete <@&{role_id}>. {why}"))
	if not _try_later(action) :
		BoosterRoleTransactions().delete_role(role_id)


def _try_later(action: Action) -> bool :
	"""Books the action again in an hour. False if it was tried for a day already."""
	tries = action.details.get("tries", 0) + 1
	if tries > MAX_TRIES :
		logging.error(f"Booster role in {action.guild_id}: gave up on deleting it")
		return False
	Scheduler.schedule(action.guild_id, KIND, _now() + RETRY, target_id=action.target_id,
	                   details={**action.details, "tries" : tries})
	return True


async def _delete(guild: discord.Guild, role_id: int, reason: str) -> str | None :
	"""Deletes the role. Returns why it's still there, for staff, or None if it's gone."""
	role = guild.get_role(role_id)
	if role is None :
		return None
	if why := cannot_give(role) :
		return why
	try :
		await role.delete(reason=reason)
	except discord.NotFound :
		pass
	except discord.HTTPException as e :
		return f"Discord didn't let me delete it ({e.status})."
	return None


def forget_role(guild_id: int, role_id: int) -> None :
	"""The role is gone: nothing about it has to happen any more."""
	member_id = BoosterRoleTransactions().delete_role(role_id)
	if member_id is not None :
		Scheduler.cancel(guild_id, KIND, target_id=member_id)


# == Personal data ==

def rows_of(user_id: int) -> list[BoosterRoles] :
	return BoosterRoleTransactions().of_member(user_id)


def forget_member(user_id: int) -> int :
	"""For /gdpr removal: deletes the member's rows, and their roles within a minute. Raises if it fails."""
	rows = rows_of(user_id)
	for row in rows :
		Scheduler.cancel(row.server_id, KIND, target_id=user_id)
		Scheduler.schedule(row.server_id, KIND, _now(), details={"role" : row.role_id})
		BoosterRoleTransactions().delete_role(row.role_id)
		_changed.pop((row.server_id, user_id), None)
	return len(rows)
