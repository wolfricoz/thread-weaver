"""What staff mode needs, for the permission check (/config permissioncheck, runbook item 17-1)."""
from collections.abc import Iterator

import discord

from classes.kernel.PermissionChecks import ERROR, ROLE, Check, server, setting
from classes.staffmode import ApproverGuards, Protected, Role, Settings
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
	yield from _approver_role(guild)
	for channel in Protected.missing(guild)[:5] :
		yield Check(ROLE, TITLE, ERROR, f"{channel.mention} is protected, but the Staff mode role isn't blocked there, so nobody "
		                                f"gets staff mode. I need **Manage Channels** and **Manage Permissions** in that channel.",
		            role=found)
	for role_id in Settings.requesters(guild.id) :
		if guild.get_role(role_id) is None :
			yield Check(ROLE, TITLE, ERROR, "A role that could ask for staff mode was deleted. Take it off with `/staffmode "
			                                "requester`.", key=ConfigMapping.STAFFMODE_REQUESTERS)


def _approver_role(guild: discord.Guild) -> Iterator[Check] :
	if Settings.approver_role(guild.id) is None :
		return
	approvers = ApproverGuards.role(guild)
	if approvers is None :
		yield Check(ROLE, TITLE, ERROR, "The approver role was deleted. Pick another one with `/staffmode approverrole`.",
		            key=ConfigMapping.STAFFMODE_APPROVER_ROLE)
		return
	for role in ApproverGuards.can_hand_out(guild) :
		yield Check(ROLE, TITLE, ERROR, f"Members with {role.mention} can give someone {approvers.mention}, the role that approves "
		                                f"staff mode. Drag {approvers.mention} above it in **Server Settings → Roles**, or take "
		                                f"Manage Roles away from {role.mention}.", role=role)
