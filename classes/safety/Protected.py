"""When the Safety module can't be switched off just like that."""
import discord

from classes.safety import AntiNuke, Lockdown
from classes.staffmode import Settings as StaffMode


def why_not_off(member: discord.Member) -> str | None :
	"""Why this member can't switch the module off now, or None. While channels are locked it has to stay on: its commands
	are the way to open them again. And whoever takes over a staff account must not be able to switch anti-nuke off."""
	names = {Lockdown.PANIC : "Panic mode is on. End it with `/panic off` first.",
	         Lockdown.RAID  : "Raid protection is on. End it with `/raid end` first."}
	if why := next((names[reason] for reason in names if Lockdown.get(member.guild.id, reason)), None) :
		return why
	if AntiNuke.is_on(member.guild.id) and member.id != member.guild.owner_id :
		return "Anti-nuke is part of this module and it's on, so only the server owner can switch the module off."
	if StaffMode.is_on(member.guild.id) and member.id != member.guild.owner_id :
		return "Staff mode is part of this module and it's on, so only the server owner can switch the module off."
	return None
