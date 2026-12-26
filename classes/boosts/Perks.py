"""Extra roles for members while they boost (section 16, runbook item 16-2).

Staff pick the roles with /boost setup. A booster gets them when the boost starts and loses them GRACE after it ends,
because a boost sometimes lapses for a day when it's renewed. Boosting again in that time cancels the removal.

- The removal is a timed action (classes/kernel/Scheduler.py), so it survives a restart. It remembers which roles were
  perks when the boost ended. It can run at any moment, also early (/gdpr removal does that): take_back() asks Discord
  whether the member boosts, and then leaves them alone.
- It also runs while the module is off: the bot takes back what it gave.
- A perk may not make anyone staff: automatic_role_problem() is asked when a role is picked and again when it's given.
- The same timed action takes back the role that a booster picked (classes/boosts/ReadyRoles.py).
- A role is on one of the two lists, never on both: change_list() refuses it. Otherwise nobody could tell whether a
  booster has it as a perk or because they picked it.
- Taking a role off the list takes it from the boosters too. Otherwise they would keep it after their boost, because
  nobody would know any more that it was a perk.

Letting boosters do what automod stops others from doing needs nothing here: staff pick the Server Booster role as an
exemption in the automod rule.
"""
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

import discord

from classes.automation.common import Refused
from classes.kernel import Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.Scheduler import Action
from classes.kernel.config.utils import ConfigUtils
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import role_not_given, role_not_taken
from classes.permissions.Roles import automatic_role_problem, cannot_give, outranks, safe_name
from classes.support.PermissionNotice import PermissionNotice
from database.transactions.BoosterRoleTransactions import BoosterRoleTransactions
from resources.configs.ConfigMapping import ConfigMapping

KIND = "remove_boost_perks"
GRACE = timedelta(days=3)
# When Discord doesn't answer, try again every hour for a day.
RETRY, MAX_TRIES = timedelta(hours=1), 24
# As many as a menu in Discord lets you pick.
MAX_ROLES = 25
# For each list of roles: the other list, and what a role on that one is.
_OTHER_LIST = {
	ConfigMapping.BOOST_PERK_ROLES  : (ConfigMapping.BOOST_READY_ROLES, "one of the roles that boosters can pick"),
	ConfigMapping.BOOST_READY_ROLES : (ConfigMapping.BOOST_PERK_ROLES, "an extra role that every booster gets"),
}


# == Settings ==

def roles(guild: discord.Guild, key: str = ConfigMapping.BOOST_PERK_ROLES) -> list[discord.Role] :
	"""The perk roles that still exist, highest first. `key` is for another list of roles."""
	chosen = ConfigData().get_id_list(guild.id, key)
	return sorted((role for role_id in chosen if (role := guild.get_role(role_id)) is not None), reverse=True)


def set_roles(by: discord.Member, chosen: list[discord.Role]) -> None :
	"""Changes the list, and gives and takes the roles that changed for everyone who boosts now. Raises Refused, and
	then nothing changed."""
	added, removed = change_list(by, ConfigMapping.BOOST_PERK_ROLES, chosen)
	for member in by.guild.premium_subscribers :
		if any(role not in member.roles for role in added) :
			Queue().add(_give(member, added), priority=0)
		if any(role in member.roles for role in removed) :
			Queue().add(take(member, removed, "No longer a booster perk"), priority=0)


def change_list(by: discord.Member, key: str, chosen: list[discord.Role]) -> tuple[list[discord.Role], list[discord.Role]] :
	"""Checks and saves one of the lists of booster roles. Returns the roles that are new and those that went. Raises
	Refused, and then nothing changed."""
	guild, before = by.guild, roles(by.guild, key)
	other, what = _OTHER_LIST[key]
	added, removed = [r for r in chosen if r not in before], [r for r in before if r not in chosen]
	if len(chosen) > MAX_ROLES :
		raise Refused(f"You can pick at most {MAX_ROLES} roles.")
	for role in added :
		if why := automatic_role_problem(role) :
			raise Refused(why)
		if role.id in ConfigData().get_id_list(guild.id, other) :
			raise Refused(f"**{safe_name(role.name)}** is already {what}. Take it off that list first.")
		if BoosterRoleTransactions().is_booster_role(role.id) :
			raise Refused(f"**{safe_name(role.name)}** belongs to a member who made it for their boost, so others can't get it.")
	for role in added + removed :
		if not outranks(by, role) :
			raise Refused(f"**{safe_name(role.name)}** is not below your highest role, so you can't change it here.")
	if added or removed :
		ConfigData().set_id_list(guild.id, key, {role.id for role in chosen})
		Queue().add(ConfigUtils.log_change(guild, {key : ", ".join(role.mention for role in chosen) or None},
		                                   user_name=by.mention), priority=0)
	return added, removed


def forget_role(role: discord.Role) -> None :
	"""The role was deleted."""
	for key in _OTHER_LIST :
		ConfigData().remove_from_id_list(role.guild.id, key, role.id)


# == Giving ==

def on_start(member: discord.Member, new: bool) -> None :
	"""A boost started (Tracking.ON_START)."""
	Scheduler.cancel(member.guild.id, KIND, target_id=member.id)
	if roles(member.guild) :
		Queue().add(_give(member))


def give_again(guild: discord.Guild) -> int :
	"""Gives every booster the roles they miss, for when something was wrong before. Returns how many boosters."""
	wanted = [role for role in roles(guild) if automatic_role_problem(role) is None]
	missing = [member for member in guild.premium_subscribers if any(role not in member.roles for role in wanted)]
	for member in missing :
		Queue().add(_give(member, wanted), priority=0)
	return len(missing)


async def _give(member: discord.Member, wanted: Iterable[discord.Role] | None = None) -> None :
	guild = member.guild
	member = guild.get_member(member.id)  # as they are now, not when this was queued
	if member is None or member.premium_since is None :
		return
	for role in roles(guild) if wanted is None else wanted :
		if role in member.roles or guild.get_role(role.id) is None :
			continue
		why = automatic_role_problem(role)
		if why is None :
			try :
				await member.add_roles(role, reason="Booster perk")
				continue
			except discord.Forbidden :
				why = f"Discord didn't let me give **{safe_name(role.name)}**."
		await _report(role, role_not_given(member, why))


# == Taking back ==

def on_end(server_id: int, member_id: int, has_left: bool) -> None :
	"""A boost ended (Tracking.ON_END). Someone who left has no roles to lose."""
	Scheduler.cancel(server_id, KIND, target_id=member_id)
	given = {role_id for key in _OTHER_LIST for role_id in ConfigData().get_id_list(server_id, key)}
	if given and not has_left :
		Scheduler.schedule(server_id, KIND, datetime.now(timezone.utc) + GRACE, target_id=member_id,
		                   details={"roles" : sorted(given)})


async def take_back(bot: discord.Client, action: Action) -> None :
	"""The timed action."""
	guild = bot.get_guild(action.guild_id)
	if guild is None :  # the bot has left it
		return
	if guild.unavailable :
		_try_later(action)
		return
	try :
		# Not from memory: this must never hit someone who does boost.
		member = await guild.fetch_member(action.target_id)
		if member.premium_since is None :
			given = [role for role_id in action.details.get("roles", []) if (role := guild.get_role(role_id)) is not None]
			await take(member, given, "Their boost ended")
	except discord.NotFound :
		logging.info(f"Boost perks in {guild.id}: the member is gone")
	except discord.HTTPException as e :
		logging.warning(f"Boost perks in {guild.id}: trying again later: {e}")
		_try_later(action)


def _try_later(action: Action) -> None :
	tries = action.details.get("tries", 0) + 1
	if tries > MAX_TRIES :
		logging.error(f"Boost perks in {action.guild_id}: gave up on taking them back")
		return
	Scheduler.schedule(action.guild_id, KIND, datetime.now(timezone.utc) + RETRY, target_id=action.target_id,
	                   details={**action.details, "tries" : tries})


async def take(member: discord.Member, unwanted: Iterable[discord.Role], reason: str) -> list[discord.Role] :
	"""Takes the roles that the member has. Returns the ones that couldn't be taken; staff are told."""
	stuck = []
	for role in unwanted :
		if role not in member.roles :
			continue
		why = cannot_give(role)
		if why is None :
			try :
				await member.remove_roles(role, reason=reason)
				continue
			except discord.Forbidden :
				why = "Discord didn't let me."
		stuck.append(role)
		await _report(role, role_not_taken(member, role, why))
	return stuck


async def _report(role: discord.Role, entry) -> None :
	"""Tells staff what didn't work. The bot's own permissions and place in the role list have their notice too."""
	me = role.guild.me
	LogRouter.post(role.guild, LogCategory.MODERATION, entry)
	if not me.guild_permissions.manage_roles or role >= me.top_role :
		await PermissionNotice.notify(role.guild, missing=["manage_roles"], purpose="give and take the booster perks")
