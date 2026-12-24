"""What staff mode needs, for the permission check (/config permissioncheck, runbook item 17-1)."""
from collections.abc import Iterator

import discord

from classes.kernel.PermissionChecks import ERROR, ROLE, Check, server, setting
from classes.staffmode import Role, Settings
from resources.configs.ConfigMapping import ConfigMapping

POST = ["view_channel", "send_messages"]
TITLE = "Staff mode"


def checks(guild: discord.Guild) -> Iterator[Check] :
	if not Settings.is_on(guild.id) :
		return
	yield server(guild, "view_audit_log", "see what someone in staff mode deletes")
	yield setting(guild, "Staff mode requests", ConfigMapping.STAFFMODE_CHANNEL, POST, "/staffmode channel")
	found = Role.role(guild)
	why = Role.problem(guild)
	yield Check(ROLE, TITLE, ERROR, why, role=found) if why else Check(ROLE, TITLE, text=f"{found.mention} is ready", role=found)
	for role_id in Settings.requesters(guild.id) :
		if guild.get_role(role_id) is None :
			yield Check(ROLE, TITLE, ERROR, "A role that could ask for staff mode was deleted. Take it off with `/staffmode "
			                                "requester`.", key=ConfigMapping.STAFFMODE_REQUESTERS)
