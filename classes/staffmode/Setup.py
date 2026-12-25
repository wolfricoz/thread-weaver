"""Changing staff mode's settings (runbook item 17-1). For /staffmode, and later for the dashboard.

Every function takes the member who asks (`by`), refuses anyone but the server owner, saves, logs, and returns the reply:

	text = await Setup.set_up(by, role, channel)          # StaffModeError says why nothing happened

These are the only way to change the settings: writing the `config` keys directly skips the limits, the log and the owner
check. Settings.py says what is left of such a value when it's read.
"""
import discord

from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.config.utils import ConfigUtils
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions import Overrides, Templates
from classes.permissions.Overrides import with_inside
from classes.permissions.Templates import TemplateError
from classes.safety import Lockdown
from classes.staffmode import ApproverGuards, Protected, Role, Settings
from classes.staffmode.Settings import NAMED, StaffModeError
from classes.support.PermissionNotice import humanize_permission
from database.transactions.StaffModeTransactions import StaffModeTransactions
from resources.configs.ConfigMapping import ConfigMapping


def owner_only(by: discord.Member) -> None :
	if by.id != by.guild.owner_id :
		raise StaffModeError("Only the server owner can change staff mode.")


def _save(by: discord.Member, key: str, value: str | int | None, shown: str | None = None) -> None :
	"""Saves a setting, checks that it really is saved, and logs it. None: back to the default."""
	guild_id = by.guild.id
	if value is None :
		ConfigData().remove_key(guild_id, key)
	else :
		ConfigData().add_key(guild_id, key, str(value), overwrite=True)
	stored = ConfigData().get_guild(guild_id).get(key)
	if (stored is None) != (value is None) or value is not None and str(stored) != str(value) :
		raise StaffModeError("I couldn't save that. Try again in a moment.")
	Queue().add(ConfigUtils.log_change(by.guild, {key : shown if shown is not None else value}, user_name=by.mention))


def _save_ids(by: discord.Member, key: str, ids: set[int]) -> None :
	_save(by, key, ",".join(str(i) for i in sorted(ids)) or None)


def _log(by: discord.Member, text: str) -> None :
	"""For what decides who gets power: always in the moderation log, also when changed settings aren't logged."""
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.staff_mode(f"{by.mention} {text}"))


def _own_role(role: discord.Role, what: str) -> None :
	if role.is_default() or role.managed :
		raise StaffModeError("Pick a role you hand out yourself, not @\u200beveryone or one managed by Discord or a bot.")
	if role.id == Settings.role_id(role.guild.id) :
		raise StaffModeError(f"The Staff mode role itself can't be {what}.")


# == Switching on and off ==

async def set_up(by: discord.Member, role: discord.Role, channel: discord.TextChannel | None = None) -> str :
	"""The first steps in one go: who may ask, where requests go, the Staff mode role, and on."""
	owner_only(by)
	if role.id not in Settings.requesters(by.guild.id) :
		add_requester(by, role)
	if channel is not None :
		set_channel(by, channel)
	return await switch(by, True)


async def switch(by: discord.Member, on: bool) -> str :
	owner_only(by)
	guild = by.guild
	if not on :
		_save(by, ConfigMapping.STAFFMODE_ENABLED, "DISABLED")
		_log(by, "switched staff mode off.")
		from classes.staffmode import Watch  # it uses this file
		await Watch.look(guild)
		return "Staff mode is off, and nobody is in it any more."
	if not Settings.requesters(guild.id) :
		raise StaffModeError("Nobody could ask for it yet. Choose who can with `/staffmode setup`.")
	made = await Role.ready(guild)
	await Protected.ensure(guild)
	_save(by, ConfigMapping.STAFFMODE_ENABLED, "ENABLED")
	_log(by, "switched staff mode on.")
	return f"Staff mode is on, with the role {made.mention}: {describe_permissions(guild.id)}."


# == Who can ask, and where ==

def add_requester(by: discord.Member, role: discord.Role) -> str :
	owner_only(by)
	_own_role(role, "used to ask for staff mode")
	found = Settings.requesters(by.guild.id)
	if role.id in found :
		raise StaffModeError(f"Members with {role.mention} can ask for staff mode already.")
	if len(found) >= Settings.MAX_REQUESTERS :
		raise StaffModeError(f"You can pick {Settings.MAX_REQUESTERS} roles.")
	_save_ids(by, ConfigMapping.STAFFMODE_REQUESTERS, found | {role.id})
	_log(by, f"let members with {role.mention} ask for staff mode.")
	return f"Members with {role.mention} can now ask for staff mode."


def remove_requester(by: discord.Member, role_id: int) -> str :
	owner_only(by)
	found = Settings.requesters(by.guild.id)
	if role_id not in found :
		raise StaffModeError("Members with that role couldn't ask for staff mode.")
	_save_ids(by, ConfigMapping.STAFFMODE_REQUESTERS, found - {role_id})
	_log(by, f"no longer lets members with <@&{role_id}> ask for staff mode.")
	return f"Members with <@&{role_id}> can no longer ask for staff mode."


def set_channel(by: discord.Member, channel: discord.TextChannel | None) -> str :
	owner_only(by)
	if channel is not None :
		held = channel.permissions_for(by.guild.me)
		if missing := [name for name in ("view_channel", "send_messages") if not getattr(held, name)] :
			raise StaffModeError(f"I need {' and '.join(f'**{humanize_permission(name)}**' for name in missing)} in "
			                     f"{channel.mention} to post requests there.")
	_save(by, ConfigMapping.STAFFMODE_CHANNEL, channel.id if channel else None, f"#{channel.name}" if channel else None)
	if channel is None :
		return "Requests now only go to the approvers by DM."
	text = f"Requests are now also posted in {channel.mention}."
	if channel.permissions_for(by.guild.default_role).view_channel :
		text += " ⚠️ Everyone can see that channel. Pick one that only staff can see."
	return text


# == Approving ==

def set_approval(by: discord.Member, needed: bool) -> str :
	owner_only(by)
	Settings.save_state(by.guild.id, approval_off=not needed)
	_save(by, ConfigMapping.STAFFMODE_APPROVAL, "ENABLED" if needed else "DISABLED")
	_log(by, "made approval required for staff mode." if needed else "let staff start staff mode **without approval**.")
	if needed :
		return "Someone now has to approve every request for staff mode."
	return ("Staff now get staff mode at once, without approval. ⚠️ Whoever takes over one of their accounts gets it too; "
	        "the delete cap and protected channels still count.")


def add_approver(by: discord.Member, member: discord.Member) -> str :
	owner_only(by)
	found = Settings.approvers(by.guild.id)
	if member.id == by.id :
		raise StaffModeError("You can always approve requests, so you don't have to be on the list.")
	if member.bot :
		raise StaffModeError("A bot can't approve requests.")
	if member.id not in found and len(found) >= Settings.MAX_APPROVERS :
		raise StaffModeError(f"You can name {Settings.MAX_APPROVERS} approvers. Use an approver role for more.")
	# The one time this is written without a date: the owner chose them, so they don't have to wait.
	StaffModeTransactions().remove_grant(by.guild.id, member.id, NAMED)
	StaffModeTransactions().add_grant(by.guild.id, member.id, NAMED, None)
	if member.id not in found :
		_save_ids(by, ConfigMapping.STAFFMODE_APPROVERS, found | {member.id})
	_log(by, f"put {member.mention} on the list of who can approve staff mode.")
	return f"{member.mention} can now approve staff mode, except their own."


def remove_approver(by: discord.Member, member_id: int) -> str :
	owner_only(by)
	found = Settings.approvers(by.guild.id)
	if member_id not in found :
		raise StaffModeError("They aren't on the list of approvers.")
	_save_ids(by, ConfigMapping.STAFFMODE_APPROVERS, found - {member_id})
	StaffModeTransactions().remove_grant(by.guild.id, member_id, NAMED)
	_log(by, f"took <@{member_id}> off the list of who can approve staff mode.")
	return f"<@{member_id}> can no longer approve staff mode" + (
		", unless they have the approver role." if Settings.approver_role(by.guild.id) else ".")


def set_approver_role(by: discord.Member, role: discord.Role | None) -> str :
	owner_only(by)
	if role is not None :
		_own_role(role, "the approver role")
	_save(by, ConfigMapping.STAFFMODE_APPROVER_ROLE, role.id if role else None, f"@{role.name}" if role else None)
	if role is None :
		_log(by, "removed the approver role of staff mode.")
		return "There is no approver role any more. You and the approvers you named can still approve."
	ApproverGuards.adopt(by.guild)
	_log(by, f"made {role.mention} the approver role of staff mode.")
	hours = Settings.waiting_hours(by.guild.id)
	text = (f"Members with {role.mention} can approve staff mode once they have had the role for {hours} hours. For who has it "
	        f"now, that starts now. To let someone approve at once, name them with `/staffmode approver`.")
	if risky := ApproverGuards.can_hand_out(by.guild) :
		text += (f"\n⚠️ Members with {', '.join(found.mention for found in risky[:10])} can give that role to someone. To prevent "
		         f"that, drag {role.mention} above those roles in **Server Settings → Roles**.")
	return text


def set_waiting(by: discord.Member, hours: int) -> str :
	"""The waiting period can only go up: whoever takes over the owner's staff can't shorten it for themselves."""
	owner_only(by)
	now = Settings.waiting_hours(by.guild.id)
	if not Settings.MIN_WAITING <= hours <= Settings.MAX_WAITING :
		raise StaffModeError(f"Pick {Settings.MIN_WAITING} to {Settings.MAX_WAITING} hours.")
	if hours < now :
		raise StaffModeError(f"The waiting period is {now} hours, and it can only go up. To let someone approve at once, name "
		                     f"them with `/staffmode approver`.")
	Settings.save_state(by.guild.id, waiting_hours=hours)
	_save(by, ConfigMapping.STAFFMODE_WAITING_HOURS, hours)
	return f"Someone who gets the approver role now has to wait {hours} hours before they can approve."


# == Limits ==

def set_cap(by: discord.Member, deletions: int, minutes: int | None = None) -> str :
	owner_only(by)
	if not 1 <= deletions <= Settings.MAX_CAP :
		raise StaffModeError(f"Pick 1 to {Settings.MAX_CAP} deletions. The delete cap can't be switched off.")
	if minutes is not None and not Settings.MIN_WINDOW <= minutes <= Settings.MAX_WINDOW :
		raise StaffModeError(f"Pick {Settings.MIN_WINDOW} to {Settings.MAX_WINDOW} minutes.")
	_save(by, ConfigMapping.STAFFMODE_CAP, deletions)
	if minutes is not None :
		_save(by, ConfigMapping.STAFFMODE_CAP_MINUTES, minutes)
	return describe_cap(by.guild.id)


def set_maximum(by: discord.Member, minutes: int) -> str :
	owner_only(by)
	if minutes not in Settings.DURATIONS :
		raise StaffModeError("Pick 15 minutes, 1 hour or 4 hours.")
	_save(by, ConfigMapping.STAFFMODE_MAX_MINUTES, minutes)
	return f"Staff mode can now last {Settings.DURATIONS[minutes]} at most, extensions included. Sessions that run keep their end."


async def set_permissions(by: discord.Member, name: str) -> str :
	"""What the role can do: one of the presets, or everything that one of the server's own templates allows."""
	owner_only(by)
	guild_id = by.guild.id
	if name in Settings.PRESETS :
		value = Settings.PRESETS[name]
	else :
		value = from_template(guild_id, name)
	_save(by, ConfigMapping.STAFFMODE_PERMISSIONS, value)
	_log(by, f"changed what staff mode allows: {describe_permissions(guild_id)}.")
	text = f"Staff mode now allows: {describe_permissions(guild_id)}."
	if Role.role(by.guild) is not None :
		await Role.ready(by.guild)
	return text


def from_template(guild_id: int, name: str) -> int :
	"""The permissions a template of the server allows, as far as they are for channels. Raises StaffModeError."""
	try :
		entries_ = Templates.get(guild_id, name).entries
	except TemplateError as e :
		raise StaffModeError(str(e)) from None
	value = 0
	for override in entries_.values() :
		value |= override.allow
	if value & discord.Permissions(administrator=True).value :
		raise StaffModeError("That template allows Administrator, which staff mode can never have: it goes past protected "
		                     "channels.")
	if not value & Settings.ALLOWED :
		raise StaffModeError("That template allows nothing, so staff mode would do nothing. Pick another one.")
	return value & Settings.ALLOWED


# == Protected channels ==

async def protect(by: discord.Member, channel: discord.abc.GuildChannel) -> str :
	owner_only(by)
	guild = by.guild
	found = {picked.id for picked in Protected.picked(guild)}
	if channel.id in found :
		raise StaffModeError(f"{channel.mention} is protected already.")
	if len(found) >= Settings.MAX_PROTECTED :
		raise StaffModeError(f"You can pick {Settings.MAX_PROTECTED} channels. Pick a category to protect every channel in it.")
	if why := Lockdown.refusal(guild.id, with_inside([channel], True)) :
		raise StaffModeError(why)
	if any(row.channel_id == channel.id for row in StaffModeTransactions().hidden(guild.id)) :
		raise StaffModeError(f"Staff mode is deleting {channel.mention}. Undo that first, with `/staffmode undo`.")
	_save_ids(by, ConfigMapping.STAFFMODE_PROTECTED, found | {channel.id})
	_log(by, f"protected {channel.mention} from staff mode.")
	inside = ", with every channel in it," if isinstance(channel, discord.CategoryChannel) else ""
	text = f"{channel.mention}{inside} is now protected: nobody in staff mode can change or delete it."
	if failed := await Protected.add(guild, channel, by.id) :
		return f"{_not_done('protect', failed)} Until that's fixed, nobody gets staff mode. I keep trying."
	return text


async def unprotect(by: discord.Member, channel: discord.abc.GuildChannel) -> str :
	owner_only(by)
	guild = by.guild
	found = {picked.id for picked in Protected.picked(guild)}
	if channel.id not in found and channel in Protected.channels(guild) :
		raise StaffModeError(f"{channel.mention} is protected because its category is. Unpick {channel.category.mention}, or move "
		                     f"the channel out of it.")
	if why := Lockdown.refusal(guild.id, with_inside([channel], True)) :
		raise StaffModeError(why)
	if channel.id in found :
		_save_ids(by, ConfigMapping.STAFFMODE_PROTECTED, found - {channel.id})
		_log(by, f"no longer protects {channel.mention} from staff mode.")
	if failed := await Protected.take_off(guild, channel, by.id) :
		return f"{_not_done('unprotect', failed)} Run this again to try once more."
	if channel in Protected.channels(guild) :
		return f"You unpicked {channel.mention}, but it stays protected because its category is."
	return f"{channel.mention} is not protected from staff mode."


def _not_done(what: str, failed: list[tuple]) -> str :
	shown = ", ".join(f"{channel.mention} ({reason})" for channel, reason in failed[:5])
	return f"❗ I couldn't {what} {shown}{f' and {len(failed) - 5} more' if len(failed) > 5 else ''}."


async def set_strict(by: discord.Member, on: bool) -> str :
	owner_only(by)
	guild_id = by.guild.id
	if on and not AccessControl().is_premium(guild_id) :
		raise StaffModeError("Strict mode is only for servers with premium.")
	_save(by, ConfigMapping.STAFFMODE_STRICT, "ENABLED" if on else "DISABLED")
	_log(by, f"switched staff mode's strict mode {'on' if on else 'off'}.")
	if Role.role(by.guild) is not None :
		await Role.ready(by.guild)
	return f"Strict mode is {'on' if on else 'off'}. Staff mode now allows: {describe_permissions(guild_id)}."


# == In words ==

def describe_permissions(guild_id: int) -> str :
	names = Overrides.names_of(Settings.permissions(guild_id).value)
	if not names :
		return "nothing in Discord itself; channels are deleted with `/staffmode delete`"
	return ", ".join(f"**{humanize_permission(name)}**" for name in names)


def describe_cap(guild_id: int) -> str :
	most, minutes = Settings.cap(guild_id), int(Settings.window(guild_id).total_seconds() // 60)
	return (f"In staff mode someone can delete **{most}** channel{'' if most == 1 else 's'}, roles or webhooks within {minutes} "
	        f"minutes. One more, and their staff mode ends and I bring the channels back.")


def templates(guild_id: int) -> list[str] :
	"""What /staffmode permissions offers."""
	return [*Settings.PRESETS, *(template.name for template in Templates.custom(guild_id))]


def named(roles: set[int]) -> str :
	return ", ".join(f"<@&{role_id}>" for role_id in sorted(roles)) or "nobody yet"

