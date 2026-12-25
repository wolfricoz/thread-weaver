"""The guards on who can approve staff mode (runbook item 17-4).

Whoever takes over a staff account could give it the approver role, and approve themselves with a second account. So:
- Someone who gets the role can't approve for the waiting period: 24 hours, or more if the owner chose so. The time is in
  staff_mode_approver_grants. Without a row nobody can approve: it's noted then, and the waiting starts.
- The owner gets an alert as soon as someone has it, with who gave it.
- Anti-nuke counts giving it as handing out staff permissions (AntiNuke.threat_in()).
- The permission check names the roles that can hand it out.

A member the owner named with /staffmode approver doesn't wait. One who got on that list in another way does.
"""
from datetime import datetime, timedelta

import discord

from classes.permissions.Roles import safe_name
from classes.safety import Alerts
from classes.safety.Background import spawn
from classes.staffmode import Givers, Sessions, Settings
from classes.staffmode.Settings import NAMED
from database.transactions.StaffModeTransactions import StaffModeTransactions

NOT_YOU = "You can't approve staff mode. The server owner chooses who can."

# What each server looked like when its rows were last right, so the database is only asked after a change.
_seen: dict[int, tuple] = {}


def reset() -> None :
	"""Forgets what is in memory. For tests."""
	_seen.clear()


def role(guild: discord.Guild) -> discord.Role | None :
	return guild.get_role(Settings.approver_role(guild.id) or 0)


def _holders(guild: discord.Guild) -> set[tuple[int, int]] :
	"""Every member who is an approver by the settings, with the role they are it by."""
	found = role(guild)
	return {(user_id, NAMED) for user_id in Settings.approvers(guild.id)} | {
		(member.id, found.id) for member in (found.members if found else ()) if not member.bot}


def why_not(member: discord.Member) -> str | None :
	"""Why this member can't approve yet, or at all. None if they can. Not for the owner, who always can."""
	guild = member.guild
	mine = {(member.id, NAMED)} if member.id in Settings.approvers(guild.id) else set()
	found = role(guild)
	if found is not None and found in member.roles :
		mine.add((member.id, found.id))
	if not mine :
		return NOT_YOU
	first = None
	for _, role_id in mine :
		grant = StaffModeTransactions().grant(guild.id, member.id, role_id)
		if grant is None :
			_note(guild, {(member.id, role_id)})
			grant = StaffModeTransactions().grant(guild.id, member.id, role_id)
		if role_id == NAMED and grant.got_at is None :
			return None
		can_from = _from(guild.id, grant.got_at)
		first = min(first or can_from, can_from)
	if first <= Sessions.now() :
		return None
	return (f"You only just became an approver, so you can't approve until {discord.utils.format_dt(first, 'f')}. The server "
	        f"owner can let you approve sooner with `/staffmode approver`.")


def _from(guild_id: int, got_at: datetime | None) -> datetime :
	return (got_at or Sessions.now()) + timedelta(hours=Settings.waiting_hours(guild_id))


def _note(guild: discord.Guild, new: set[tuple[int, int]], tell: bool = True) -> None :
	"""Their waiting period starts now."""
	for member_id, role_id in sorted(new) :
		if StaffModeTransactions().add_grant(guild.id, member_id, role_id, Sessions.now()) and tell and Settings.is_on(guild.id) :
			spawn(_tell(guild, member_id, role_id), "telling about a new approver")


async def _tell(guild: discord.Guild, member_id: int, role_id: int) -> None :
	giver = await Givers.who(guild.id, member_id, role_id) if role_id != NAMED else None
	how = f"got the role <@&{role_id}>" + (f" from <@{giver}>" if giver else "") if role_id != NAMED else \
		"was put on the list of approvers, but not by you with `/staffmode approver`"
	member = guild.get_member(member_id)
	name = f" ({safe_name(str(member))})" if member else ""
	can_from = _from(guild.id, Sessions.now())
	Sessions.log(guild, f"<@{member_id}> {how}, so they can approve staff mode from {discord.utils.format_dt(can_from, 'f')}.")
	Alerts.send(guild, f"🔑 **Staff mode:** <@{member_id}>{name} {how}. From {discord.utils.format_dt(can_from, 'f')} they can "
	                   f"approve staff mode. If this wasn't meant to happen, take it away before then.")


def adopt(guild: discord.Guild) -> None :
	"""The owner just picked the approver role: they know who has it, so nobody is told. Everyone's waiting starts now."""
	sync(guild, tell=False)


def sync(guild: discord.Guild, tell: bool = True) -> None :
	"""Makes the rows match who is an approver now. A role that someone lost and got back starts the waiting again."""
	now = _holders(guild)
	if _seen.get(guild.id) == (state := (frozenset(now), Settings.is_on(guild.id))) :
		return
	known = {(row.member_id, row.role_id) for row in StaffModeTransactions().grants(guild.id)}
	for member_id, role_id in known - now :
		StaffModeTransactions().remove_grant(guild.id, member_id, role_id)
	_note(guild, now - known, tell)
	_seen[guild.id] = state


async def sweep(guild: discord.Guild) -> None :
	"""For what changed while the bot was away, and for settings that changed in the database."""
	if Settings.waiting_hours(guild.id) > max(Settings.MIN_WAITING, getattr(Settings.state(guild.id), "waiting_hours", 0)) :
		# Also a longer period that the dashboard wrote can't get shorter again.
		Settings.save_state(guild.id, waiting_hours=Settings.waiting_hours(guild.id))
	sync(guild)


def on_change(before: discord.Member, after: discord.Member) -> None :
	"""Someone's roles changed."""
	found = role(after.guild)
	if found is not None and (found in before.roles) != (found in after.roles) :
		_seen.pop(after.guild.id, None)
		sync(after.guild)


# == For the permission check ==

def can_hand_out(guild: discord.Guild) -> list[discord.Role] :
	"""Roles whose members can give someone the approver role, highest first: they can manage roles, and are above it."""
	approvers = role(guild)
	if approvers is None :
		return []
	return [found for found in reversed(guild.roles)
	        if found > approvers and found.id != getattr(guild.self_role, "id", None)
	        and (found.permissions.administrator or found.permissions.manage_roles)
	        and any(member.id not in (guild.owner_id, guild.me.id) for member in found.members)]
