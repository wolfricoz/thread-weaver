"""What happens when a member uses a role panel: the panel's mode, the checks, the role changes and the answer
(section 05, runbook items 05-1 and 05-3).

The buttons and dropdowns are in views/roles/RolePanelView.py; staff build panels with classes/roles/RolePanels.py.

- A click is answered in the queue's high lane. The roles are given and taken one by one, never as a whole list: a list
  would undo what another bot (AgeVerifier) changes at the same moment.
- discord.py hears about a role change some time after Discord made it. Two fast clicks on a "one of these" panel would
  both see the old roles and leave the member with two. So clicks by one member wait for each other (_lock), and each
  asks Discord which roles the member has now. Roles that have to go are taken first, and nothing is given that
  wouldn't fit: a failure halfway leaves too few roles, never too many.
- panel_problem() decides whether a role may be on a panel. It's asked when staff add the role, and again each time
  it's given, because a role can get powerful permissions later.
- The member always gets a private answer with what changed, also when Discord refused or something broke.
- When a role on a panel no longer works, staff hear about it (tell_staff).
"""
import asyncio
import logging
import time
import weakref
from dataclasses import dataclass, field

import discord

from classes.kernel import Modules, StaffScopes
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import role_panel
from classes.permissions.Dangerous import DANGEROUS_PERMISSIONS
from classes.permissions.Roles import cannot_give, role_problem, safe_name
from classes.support.PermissionNotice import PermissionNotice, humanize_permission
from classes.templating import fit
from database.database import RolePanelOptions, RolePanels
from database.transactions.RolePanelTransactions import RolePanelTransactions

BUTTONS, DROPDOWN = "buttons", "dropdown"
STYLES = {BUTTONS : "Buttons", DROPDOWN : "Dropdown"}

NORMAL, UNIQUE, MAX, ADD_ONLY, REMOVE_ONLY = "normal", "unique", "max", "add", "remove"
MODES = {
	NORMAL      : "Normal: pick a role to get it, pick it again to lose it",
	UNIQUE      : "One role: picking another one swaps it",
	MAX         : "Limit: at most a number of these roles",
	ADD_ONLY    : "Add only: members can't remove the roles here",
	REMOVE_ONLY : "Remove only: members can only remove the roles here",
}

COOLDOWN_SECONDS = 3
# How long staff aren't told again about the same problem with a panel.
NOTICE_SECONDS = 86400
GONE = "This role panel no longer exists."
REQUIRED_GONE = ("The role that members need to use it was deleted, so nobody can use it now. Pick another one with "
                 "`/rolepanel edit`, or @everyone for none.")
OPTION_GONE = "The role **{name}** was deleted. Take it off the panel with `/rolepanel role remove`."

# The locks of members whose click is being handled; an entry disappears when nobody uses it.
_locks: weakref.WeakValueDictionary[tuple[int, int], asyncio.Lock] = weakref.WeakValueDictionary()
# (server, member) and (panel, role, whether it was deleted) -> when it last happened (monotonic).
_clicked: dict[tuple[int, int], float] = {}
_told: dict[tuple[int, int, bool], float] = {}


def reset() -> None :
	"""Forgets the cooldowns. For tests."""
	_clicked.clear()
	_told.clear()


def _too_soon(seen: dict, key: tuple, seconds: float) -> bool :
	"""Whether this happened less than `seconds` ago. If not, it counts as happening now."""
	now = time.monotonic()
	if key in seen and now - seen[key] < seconds :
		return True
	if len(seen) >= 1000 :
		for old in [k for k, at in seen.items() if now - at >= seconds] :
			del seen[old]
	seen[key] = now
	return False


# == May this role be on a panel? ==

def panel_problem(role: discord.Role) -> str | None :
	"""Why a panel can't give this role, as a sentence for staff, or None. On top of role_problem(): nothing that makes
	someone staff, so no staff group, and no powerful permission in a single channel either."""
	if why := role_problem(role) :
		return why
	name = f"**{safe_name(role.name)}**"
	if any(group.role_id == role.id for group in StaffScopes.groups(role.guild.id)) :
		return f"{name} has a staff group, so members can't pick it themselves."
	# Without staff groups, a permission that stands for a scope makes someone staff for the bot.
	powerful = sorted({*DANGEROUS_PERMISSIONS, *(p for scope in StaffScopes.SCOPES.values() for p in scope.permissions)})

	def held(permissions: discord.Permissions) -> str :
		return ", ".join(humanize_permission(p) for p in powerful if getattr(permissions, p))

	if found := held(role.permissions) :
		return f"{name} has staff permissions, so members can't pick it themselves: {found}."
	for channel in role.guild.channels :
		allowed, _ = channel.overwrites_for(role).pair()
		if found := held(allowed) :
			return f"{name} has staff permissions in {channel.mention}, so members can't pick it themselves: {found}."
	return None


# == Modes ==

@dataclass
class Choice :
	"""The role ids a pick gives and takes, or why it can't be done."""
	give: list[int] = field(default_factory=list)
	take: list[int] = field(default_factory=list)
	refused: str | None = None


def choose(mode: str, limit: int | None, held: set[int], picked: list[int]) -> Choice :
	"""What a pick means in this mode. `held` are the roles of this panel that the member has."""
	new, again = [r for r in picked if r not in held], [r for r in picked if r in held]
	if mode == ADD_ONLY :
		return Choice(give=new) if new else Choice(refused="You already have that. You can't remove roles here.")
	if mode == REMOVE_ONLY :
		return Choice(take=again) if again else Choice(refused="You don't have that role. You can only remove roles here.")
	if mode == UNIQUE :
		if len(picked) > 1 :
			return Choice(refused="You can only have one role from this panel. Pick one.")
		return Choice(give=new, take=sorted(held)) if new else Choice(take=again)
	if mode == MAX and new and len(held) - len(again) + len(new) > _room(mode, limit) :
		return Choice(refused=f"You can have at most {_room(mode, limit)} of these roles, and you have {len(held)}. "
		                      f"Pick one you have to remove it.")
	return Choice(give=new, take=again)


def _room(mode: str, limit: int | None) -> int | float :
	"""How many roles of the panel a member may have."""
	return {UNIQUE : 1, MAX : limit or 1}.get(mode, float("inf"))


# == A click ==

@dataclass
class Outcome :
	"""What a pick changed so far, and the answer the member gets."""
	given: list[str] = field(default_factory=list)
	taken: list[str] = field(default_factory=list)
	notes: list[str] = field(default_factory=list)
	finished: bool = False

	def text(self) -> str :
		lines = [f"{label}: {', '.join(names)}" for label, names in (("Removed", self.taken), ("Added", self.given)) if names]
		notes = self.notes if self.finished else [*self.notes, "I couldn't finish this. Please try again in a minute."]
		return fit("\n".join([*(lines or ["Nothing changed."]), *dict.fromkeys(notes)]))


async def say(interaction: discord.Interaction, text: str) -> None :
	"""Answers privately. Not send_response(): when an interaction expired, that posts in the channel for everyone."""
	send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
	await send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


def refusal(interaction: discord.Interaction, panel: RolePanels | None) -> str | None :
	"""Why a click isn't handled at all, or None. A click that is handled starts the member's cooldown."""
	guild = interaction.guild
	if panel is None or guild is None or panel.server_id != guild.id :
		return GONE
	if not Modules.is_enabled(guild.id, Modules.ROLES) :
		return str(Modules.ModuleDisabled(Modules.get(Modules.ROLES)))
	if _too_soon(_clicked, (guild.id, interaction.user.id), COOLDOWN_SECONDS) :
		return f"That's a bit fast. Wait {COOLDOWN_SECONDS} seconds and pick again."
	return None


async def answer(interaction: discord.Interaction, panel_id: int, picked: list[int]) -> None :
	"""Handles a pick (option ids) and tells the member what changed. Queued, after the click was acknowledged."""
	guild, member_id, outcome = interaction.guild, interaction.user.id, Outcome()
	try :
		async with _locks.setdefault((guild.id, member_id), asyncio.Lock()) :
			await _change_roles(guild, member_id, panel_id, picked, outcome)
		outcome.finished = True
	except discord.HTTPException as e :
		logging.warning(f"Role panel {panel_id} in {guild.id}: Discord didn't answer: {e}")
	except Exception as e :
		logging.error(f"Role panel {panel_id} in {guild.id} failed: {e}", exc_info=True)
	finally :  # also when the queue stops a task that takes too long
		await say(interaction, outcome.text())


async def _change_roles(guild: discord.Guild, member_id: int, panel_id: int, picked: list[int],
                        outcome: Outcome) -> None :
	"""The panel is read here, not at the click: staff can have changed it while the click waited."""
	panel, options = RolePanelTransactions().get(panel_id), RolePanelTransactions().options(panel_id)
	if panel is None :
		outcome.notes.append(GONE)
		return
	member = await guild.fetch_member(member_id)
	if (required := panel.required_role_id) and member.get_role(required) is None :
		outcome.notes.append(_requirement(guild, panel))
		return
	labels = {option.role_id : option.label for option in options}
	wanted = [option.role_id for option in options if option.id in picked]
	if len(wanted) < len(set(picked)) :
		outcome.notes.append("A role you picked is no longer on this panel.")
	if not wanted :
		return
	held = {role.id for role in member.roles} & set(labels)
	choice = choose(panel.mode, panel.max_roles, held, wanted)
	if choice.refused :
		outcome.notes.append(choice.refused)
		return
	give = [role for role_id in choice.give if (role := _givable(guild, panel, role_id, labels[role_id], outcome))]
	if choice.give and not give and panel.mode == UNIQUE :
		return  # nothing to swap it for
	for role_id in choice.take :
		role = guild.get_role(role_id)
		if role is not None and await _apply(member.remove_roles, role, panel, outcome) :
			held.discard(role_id)
			outcome.taken.append(f"**{safe_name(role.name)}**")
	for role in give :
		if len(held) >= _room(panel.mode, panel.max_roles) :
			outcome.notes.append(f"You didn't get **{safe_name(role.name)}**: I couldn't remove the role you have.")
		elif await _apply(member.add_roles, role, panel, outcome) :
			held.add(role.id)
			outcome.given.append(f"**{safe_name(role.name)}**")


def _requirement(guild: discord.Guild, panel: RolePanels) -> str :
	role = guild.get_role(panel.required_role_id)
	if role is not None :
		return f"You need the **{safe_name(role.name)}** role to use this panel."
	tell_staff(guild, panel, panel.required_role_id, REQUIRED_GONE)
	return "Nobody can use this panel now: the role it asks for was deleted. Staff have been told."


def _givable(guild: discord.Guild, panel: RolePanels, role_id: int, label: str, outcome: Outcome) -> discord.Role | None :
	"""The role, if it may be given now. Otherwise the member and staff are told."""
	role = guild.get_role(role_id)
	if role is None :
		outcome.notes.append(f"**{safe_name(label)}** no longer exists.")
		tell_staff(guild, panel, role_id, OPTION_GONE.format(name=safe_name(label)))
	elif why := panel_problem(role) :
		outcome.notes.append(f"**{safe_name(role.name)}** can't be given right now. Staff have been told.")
		_report(guild, panel, role, why)
	else :
		return role
	return None


async def _apply(call, role: discord.Role, panel: RolePanels, outcome: Outcome) -> bool :
	"""One role change. False if Discord won't do it; the member and staff are told."""
	name = f"**{safe_name(role.name)}**"
	why = cannot_give(role)
	if why is None :
		try :
			await call(role, reason=f"Role panel {panel.id}")
			return True
		except discord.Forbidden :
			why = f"Discord didn't let me change {name}."
		except discord.HTTPException as e :
			logging.warning(f"Role panel {panel.id} in {role.guild.id}: changing role {role.id} failed: {e}")
			outcome.notes.append(f"Discord couldn't change {name}. Try again in a minute.")
			return False
	outcome.notes.append(f"I can't change {name} right now. Staff have been told.")
	_report(role.guild, panel, role, why)
	return False


# == Telling staff ==

def _report(guild: discord.Guild, panel: RolePanels, role: discord.Role, why: str) -> None :
	"""A role on the panel can't be given. Missing permissions and the role order have their own notice (01-11)."""
	if not guild.me.guild_permissions.manage_roles or role >= guild.me.top_role :
		Queue().add(PermissionNotice.notify(guild, missing=["manage_roles"], purpose="give the roles on your role panels"))
	else :
		tell_staff(guild, panel, role.id, why)


def tell_staff(guild: discord.Guild, panel: RolePanels, role_id: int, problem: str) -> None :
	"""Tells staff about a role that doesn't work on a panel, at most once a day per role: in the log, or else in a DM to
	whoever made the panel (the owner if they're no longer staff here)."""
	if _too_soon(_told, (panel.id, role_id, guild.get_role(role_id) is None), NOTICE_SECONDS) :
		return
	text = f"⚠️ Role panel **{safe_name(panel.title)}** (#{panel.id}): {problem}"
	if LogRouter.post(guild, LogCategory.BOT_SETTINGS, role_panel(text)) :
		return
	maker = guild.get_member(panel.created_by)
	if maker is None or not StaffScopes.has_scope(maker, StaffScopes.ROLE_PANELS) :
		maker = guild.owner
	if maker is not None :
		Queue().add(_dm(maker, f"On **{safe_name(guild.name)}**: {text}"))


async def _dm(member: discord.Member, text: str) -> None :
	try :
		await member.send(fit(text), allowed_mentions=discord.AllowedMentions.none())
	except discord.HTTPException as e :
		logging.info(f"Could not tell {member.id} about a role panel: {e}")
