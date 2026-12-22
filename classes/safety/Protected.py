"""When the Safety module can't be switched off just like that."""
import discord

from classes.safety import Lockdown


def why_not_off(member: discord.Member) -> str | None :
	"""Why this member can't switch the module off now, or None. While channels are locked it has to stay on: its commands
	are the way to open them again."""
	names = {Lockdown.PANIC : "Panic mode is on. End it with `/panic off` first.",
	         Lockdown.RAID  : "Raid protection is on. End it with `/raid end` first."}
	return next((names[reason] for reason in names if Lockdown.get(member.guild.id, reason)), None)
