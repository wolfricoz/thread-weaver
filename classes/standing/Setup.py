"""Changing the settings of member standing: the one write path, for modules/Standing.py and api/standing.py.

Each function takes the member who asks (`by`), raises Refused with the reason, saves and logs the change. Whether that
member may do it (the staff permission `cases.settings`) is for the caller to ask.
"""
import discord

from classes.automation.common import Refused, log_changes_by
from classes.gdpr import Pending
from classes.kernel.ConfigData import ConfigData
from classes.standing.Levels import BANWATCH, FEATURE, THRESHOLDS
from resources.configs.ConfigMapping import ConfigMapping

NOT_YET = "Member standing isn't available yet."
BANWATCH_NOT_YET = "Asking Banwatch isn't available yet."


def check_available() -> None :
	"""Refuses while the review of this feature isn't approved."""
	if Pending.is_pending(FEATURE) :
		raise Refused(NOT_YET)


def check_banwatch(on: bool) -> None :
	"""Refuses switching Banwatch on while that waits (classes/gdpr/Pending.py). Off is always possible."""
	check_available()
	if on and Pending.is_pending(BANWATCH) :
		raise Refused(BANWATCH_NOT_YET)


def set_thresholds(by: discord.Member, changes: dict[str, int | None]) -> None :
	"""`changes` has names of THRESHOLDS; None brings the default back. All are checked before any is saved."""
	check_available()
	if not changes :
		raise Refused("There is nothing to change.")
	for name, value in changes.items() :
		threshold = THRESHOLDS.get(name)
		if threshold is None :
			raise Refused("There is no such threshold.")
		if value is not None and not threshold.lowest <= value <= threshold.highest :
			raise Refused(f"{threshold.about}: pick a number from {threshold.lowest} to {threshold.highest}.")
	stored = ConfigData().get_guild(by.guild.id)
	keys = {THRESHOLDS[name].key : value for name, value in changes.items()
	        if value is not None or THRESHOLDS[name].key in stored}
	for key, value in keys.items() :
		_save(by, key, value)
	if keys :
		log_changes_by(by.guild, by, keys)


def switch_banwatch(by: discord.Member, on: bool) -> None :
	"""Whether standing also asks Banwatch how many bans it knows. Off until a server switches it on."""
	check_banwatch(on)
	value = "ENABLED" if on else "DISABLED"
	_save(by, ConfigMapping.STANDING_BANWATCH, value)
	log_changes_by(by.guild, by, {ConfigMapping.STANDING_BANWATCH : value})


def _save(by: discord.Member, key: str, value: int | str | None) -> None :
	if value is None :
		ConfigData().remove_key(by.guild.id, key)
	else :
		ConfigData().add_key(by.guild.id, key, str(value), overwrite=True)
