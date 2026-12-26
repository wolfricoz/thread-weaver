"""The Safety module's numbers and switches. They are config keys, like every other setting (ConfigMapping)."""
from classes.kernel.ConfigData import ConfigData

# What the bot needs on the server, and for what.
NEEDED = {
	"view_audit_log"  : "see who does what, for anti-nuke",
	"manage_roles"    : "lock channels and take roles from an attacker",
	"manage_channels" : "lock channels, and restore deleted ones",
	"manage_guild"    : "pause invites",
	"kick_members"    : "kick an attacker, if you choose that response",
	"moderate_members" : "time out raiders",
}


def number(guild_id: int, key: str, default: int) -> int :
	"""A setting that is a whole number. Read as stored: get_key() turns 0 and 1 into False and True."""
	value = str(ConfigData().get_guild(guild_id).get(key, "")).strip()
	return int(value) if value.isdecimal() else default


def text(guild_id: int, key: str) -> str :
	"""A setting that is a word; empty if it isn't set."""
	return str(ConfigData().get_guild(guild_id).get(key, "")).strip()


def switched_on(guild_id: int, key: str) -> bool :
	"""A switch that is off until someone turns it on."""
	return ConfigData().get_toggle(guild_id, key)


def save(guild_id: int, key: str, value: str | int | None) -> None :
	"""Saves a setting; None goes back to the default."""
	if value is None :
		ConfigData().remove_key(guild_id, key)
	else :
		ConfigData().add_key(guild_id, key, str(value), overwrite=True)
