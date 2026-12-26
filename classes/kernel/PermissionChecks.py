"""The permission check's registry: each module says what it needs, and which of it is missing (runbook item 11-2).

	@checks_for(Modules.FEEDS)
	def feeds(guild) :
		yield server(guild, "manage_roles", "give the role")            # a permission for the whole server
		yield channel("Feed", where, PERMISSIONS)                        # permissions in a channel
		yield setting(guild, "Alerts", ConfigMapping.SAFETY_ALERT_CHANNEL, NEEDED, "/safety alerts")
		yield said("Ticket type", why_not, channel=parent)               # a module's own check, in its own words

The checks of all modules are in classes/permissions/ModuleChecks.py. A new module adds a function there, and asks the
checks it already has instead of writing them again. Only modules that are switched on are asked. `run()` is used by
classes/configsetup.py, which makes the answer for Discord and for the dashboard.

A check with `optional=True` is shown, but it isn't a problem. Everything about a channel must have that channel in
`channel` or as a mention in its text: that's how channels that someone can't see are left out for them.
"""
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.support.PermissionNotice import humanize_permission

SERVER, CHANNEL, ROLE = "server", "channel", "role"
# The words AgeVerifier's check uses, so the dashboard shows both bots the same way.
OK, MISSING, NOT_SET, ERROR = "ok", "missing", "not_set", "error"

Channel = discord.abc.GuildChannel | discord.Thread
MENTION = re.compile(r"<#(\d+)>")


@dataclass(frozen=True)
class Check :
	"""One thing that was checked for a module."""
	kind: str
	title: str
	status: str = OK
	# For staff: what's wrong, and how to fix it if that isn't granting `missing`. Channels and roles are mentions.
	text: str = "All required permissions are set"
	key: str = ""  # the setting it's about, if there is one
	channel: Channel | None = None
	role: discord.Role | None = None
	missing: tuple[str, ...] = ()
	optional: bool = False
	module: str = ""

	@property
	def is_issue(self) -> bool :
		"""Whether staff have to do something. An optional setting that isn't set is a choice."""
		return self.status != OK and not self.optional

	def channel_ids(self) -> set[int] :
		"""Every channel this says something about."""
		return {int(found) for found in MENTION.findall(self.text)} | ({self.channel.id} if self.channel else set())


Checks = Callable[[discord.Guild], Iterable[Check]]
_registry: dict[str, list[Checks]] = {}


def checks_for(module: str) -> Callable[[Checks], Checks] :
	"""Registers a function that checks what a module needs."""
	Modules.get(module)  # a typo fails when the bot starts

	def add(function: Checks) -> Checks :
		_registry.setdefault(module, []).append(function)
		return function

	return add


def registered() -> set[str] :
	return set(_registry)


def run(guild: discord.Guild) -> list[Check] :
	"""The checks of every module that is on. One that fails is shown as such, and the others go on."""
	found = []
	for name, module in Modules.REGISTRY.items() :
		if name not in _registry or not Modules.is_enabled(guild.id, name) :
			continue
		for function in _registry[name] :
			try :
				found += [replace(check, module=name) for check in function(guild)]
			except Exception as e :
				logging.error(f"The permission check of {name} failed in {guild.id}: {type(e).__name__}", exc_info=True)
				found.append(Check(CHANNEL, module.label, ERROR, "Something went wrong while checking this. Try again later.",
				                   module=name))
	return found


def merged(checks: Iterable[Check]) -> list[Check] :
	"""What two modules share once, such as a permission or the moderation log. Needed by one is needed."""
	found: dict[tuple, Check] = {}
	for check in checks :
		where = check.channel.id if check.channel else None
		same = (check.kind, check.title, check.key, where, "" if check.kind == SERVER else check.text)
		if same not in found or (found[same].optional and not check.optional) :
			found[same] = check
	return list(found.values())


# == What a module can say ==

def server(guild: discord.Guild, permission: str, why: str, *, optional: bool = False) -> Check :
	"""A permission the bot needs on the whole server. `why` completes "so I can ..."."""
	granted = getattr(guild.me.guild_permissions, permission)
	return Check(SERVER, humanize_permission(permission), OK if granted else MISSING, f"So I can {why}",
	             missing=() if granted else (permission,), optional=optional)


def channel(title: str, where: Channel, needs: Iterable[str], *, key: str = "", optional: bool = False) -> Check :
	"""The permissions the bot needs in a channel. `needs` says Send Messages; in a thread Discord checks Send Messages in
	Threads instead."""
	in_thread = isinstance(where, discord.Thread)
	needs = ["send_messages_in_threads" if in_thread and name == "send_messages" else name for name in needs]
	missing = tuple(check_missing_channel_permissions(where, needs))
	if not missing :
		return Check(CHANNEL, title, key=key, channel=where)
	return Check(CHANNEL, title, MISSING, f"{where.mention} is missing: {', '.join(map(humanize_permission, missing))}",
	             key, where, missing=missing, optional=optional)


def setting(guild: discord.Guild, title: str, key: str, needs: Iterable[str], command: str,
            required: bool = False) -> Check :
	"""A channel that staff pick with a command."""
	value = str(ConfigData().get_guild(guild.id).get(key) or "").strip()
	if not value.isdecimal() :
		text = f"Required, not set. Pick one with `{command}`." if required else f"Optional, not set (`{command}`)"
		return Check(CHANNEL, title, NOT_SET, text, key, optional=not required)
	return picked(guild, title, int(value), needs, command, key=key)


def picked(guild: discord.Guild, title: str, channel_id: int, needs: Iterable[str], command: str, *,
           key: str = "") -> Check :
	"""The permissions in a channel that is stored by its ID. It can be gone by now."""
	where = guild.get_channel_or_thread(channel_id)
	if where is None :
		return Check(CHANNEL, title, ERROR, f"The channel no longer exists. Pick another one with `{command}`.", key)
	return channel(title, where, needs, key=key)


def role_setting(guild: discord.Guild, title: str, key: str, command: str) -> Iterable[Check] :
	"""A role that staff pick with a command, which only has to exist. Nothing if there is none."""
	value = str(ConfigData().get_guild(guild.id).get(key) or "").strip()
	if value.isdecimal() and int(value) :
		role = guild.get_role(int(value))
		yield Check(ROLE, title, text=f"{role.mention} is set", key=key, role=role) if role else \
			Check(ROLE, title, ERROR, f"The role no longer exists. Pick another one with `{command}`.", key)


def said(title: str, problem: str | None, *, channel: Channel | None = None, optional: bool = False) -> Check :
	"""What a module's own check says about a channel. None: nothing is wrong."""
	if problem is None :
		return Check(CHANNEL, title, channel=channel)
	return Check(CHANNEL, title, ERROR, problem, channel=channel, optional=optional)


def given(guild: discord.Guild, title: str, role_id: int, problem: Callable[[discord.Role], str | None],
          command: str) -> Check :
	"""A role the bot hands out. `problem` is the module's own check of the role."""
	role = guild.get_role(role_id)
	if role is None :
		return Check(ROLE, title, ERROR, f"The role no longer exists. Change it with `{command}`.")
	why = problem(role)
	return Check(ROLE, title, ERROR if why else OK, why or f"I can give {role.mention}", role=role)
