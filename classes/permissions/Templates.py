"""Permission templates: named sets of channel overrides (section 14, runbook item 14-2).

	changes = Templates.plan(guild, Templates.READ_ONLY, channels)      # or the name of a server's own template
	writer = PermissionWriter(guild, changes, TEMPLATE, run_by, "Read-only")

Built in, for /permissions template apply, panic mode (03-9), locks (13-2) and staff mode (17):
- read-only: nobody can post, react, start threads or talk.
- staff-only: only the roles with a staff group (/staff group) can see the channel.
- hidden: nobody can see the channel.

A built-in template changes only the permissions it's about, for everyone who has them in the channel: a deny for
@everyone alone does nothing against a role that is allowed to post there. So other roles and members lose their own
allow, except staff roles (read-only leaves theirs, staff-only gives it to them). The bot gets an override that keeps
what it had, or it couldn't open the channel again. Administrators and the owner are never shut out; Discord ignores
overrides for them.

Read-only denies several permissions, and a bot can't deny one it doesn't have itself: the writer then refuses the
channel and says which one is missing.

A server's own template sets the permissions it names for everyone, the staff roles or single roles, and leaves the
rest of the channel as it is. It holds no members, so it can be used anywhere.
"""
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

import discord

from classes.kernel import StaffScopes
from classes.permissions import Overrides
from classes.permissions.Overrides import Override, ROLE, Target, bits
from classes.permissions.Roles import safe_name
from classes.permissions.Writer import Change, change, may_set
from classes.support.PermissionNotice import humanize_permission
from database.transactions.PermissionTemplateTransactions import PermissionTemplateTransactions

READ_ONLY, STAFF_ONLY, HIDDEN = "read-only", "staff-only", "hidden"
BUILT_IN = {
	READ_ONLY  : "Everyone can read, nobody can post, react, start threads or talk.",
	STAFF_ONLY : "Only the roles with a staff group can see the channel.",
	HIDDEN     : "Nobody can see the channel, except Administrators.",
}
WRITE = bits("send_messages", "send_messages_in_threads", "create_public_threads", "create_private_threads",
             "add_reactions")
TALK = bits("speak", "stream")
VIEW = bits("view_channel")

MAX_TEMPLATES = 25
MAX_ENTRIES = 25
NAME_LIMIT = 32

EVERYONE, STAFF, ONE_ROLE = "everyone", "staff", "role"


class Entry(NamedTuple) :
	"""Who a line of a template is for: everyone, the staff roles, or one role."""
	kind: str
	role_id: int = 0


Entries = dict[Entry, Override]


@dataclass(frozen=True)
class Template :
	"""A server's own template, as stored."""
	id: int
	name: str
	entries: Entries


class TemplateError(Exception) :
	"""A template that can't be used or saved. The message is for whoever asked."""


# == Applying ==

def plan(guild: discord.Guild, name: str, channels: Iterable[discord.abc.GuildChannel],
         fitted: bool = False) -> list[Change] :
	"""The changes that apply a template to these channels. Raises TemplateError.

	fitted: for locks in an emergency. A built-in template then leaves out the permissions the bot can't change in a
	channel, instead of the writer refusing that channel. If it can't change any, they stay in and the writer says why.
	"""
	built_in = name.strip().casefold()
	if built_in in BUILT_IN :
		staff = set(staff_roles(guild))
		if built_in == STAFF_ONLY and not staff :
			raise TemplateError(NO_STAFF)
		return [item for channel in channels for item in _built_in(channel, built_in, staff, fitted)]
	entries = get(guild.id, name).entries
	targets = _targets(guild, entries)
	return [item for channel in channels for item in _custom(channel, targets)]


NO_STAFF = ("This server has no staff roles yet. The server owner can add them with `/staff group add`; you can also make "
            "a template with your own roles with `/permissions template create`.")


def staff_roles(guild: discord.Guild) -> list[Target] :
	"""The roles with a staff group (03-1) that still exist."""
	return [Target(ROLE, group.role_id) for group in StaffScopes.groups(guild.id) if guild.get_role(group.role_id)]


def _built_in(channel: discord.abc.GuildChannel, name: str, staff: set[Target], fitted: bool) -> list[Change] :
	guild, current = channel.guild, Overrides.read(channel)
	taken = VIEW
	if name == READ_ONLY :
		silent = isinstance(channel, (discord.TextChannel, discord.ForumChannel))
		taken = WRITE if silent else WRITE | TALK
	if fitted :
		taken = taken & may_set(channel) or taken
	everyone, bot = Target(ROLE, guild.id), Target.of(guild.me)
	wanted = {everyone : current.get(everyone, Override()).merge(deny=taken)}
	if keeps := taken & Overrides.held_with(guild.me, current) :
		wanted[bot] = current.get(bot, Override()).merge(allow=keeps)
	if name == STAFF_ONLY :
		wanted |= {role : current.get(role, Override()).merge(allow=taken) for role in staff}
	left_alone = staff if name == READ_ONLY else set()
	for target, override in current.items() :
		if target not in wanted and target not in left_alone and override.allow & taken :
			wanted[target] = override.merge(neutral=override.allow & taken)
	return [change(channel, target, after) for target, after in wanted.items()]


def _targets(guild: discord.Guild, entries: Entries) -> list[tuple[Target, Override]] :
	"""Who gets what, with the most specific last: everyone, then the staff roles, then single roles."""
	found = []
	for entry in sorted(entries, key=lambda e : (EVERYONE, STAFF, ONE_ROLE).index(e.kind)) :
		if entry.kind == STAFF :
			if not (staff := staff_roles(guild)) :
				raise TemplateError(NO_STAFF)
			found += [(role, entries[entry]) for role in staff]
		else :
			role_id = guild.id if entry.kind == EVERYONE else entry.role_id
			if guild.get_role(role_id) :
				found.append((Target(ROLE, role_id), entries[entry]))
	return found


def _custom(channel: discord.abc.GuildChannel, targets: list[tuple[Target, Override]]) -> list[Change] :
	wanted, current = {}, Overrides.read(channel)
	for target, override in targets :
		before = wanted.get(target, current.get(target, Override()))
		wanted[target] = before.merge(allow=override.allow, deny=override.deny)
	return [change(channel, target, after) for target, after in wanted.items()]


# == The server's own templates ==

def custom(server_id: int) -> list[Template] :
	return [Template(row.id, row.name, _load(row.overwrites))
	        for row in PermissionTemplateTransactions().for_server(server_id)]


def get(server_id: int, name: str) -> Template :
	"""The server's own template with this name, in any case. Raises TemplateError if there is none."""
	wanted = name.strip().casefold()
	found = next((template for template in custom(server_id) if template.name.casefold() == wanted), None)
	if found is None :
		if wanted in BUILT_IN :
			raise TemplateError(f"**{wanted}** is built in, so it can't be changed or deleted.")
		raise TemplateError(f"There is no template called **{safe_name(name[:NAME_LIMIT])}**. "
		                    f"See `/permissions template list`.")
	return found


def check_new(server_id: int, name: str) -> str :
	"""The name for a new template. Raises TemplateError if it can't be used or the server has too many."""
	name = " ".join(name.split())
	if not 1 <= len(name) <= NAME_LIMIT :
		raise TemplateError(f"A template's name can have 1 to {NAME_LIMIT} characters.")
	taken = [template.name.casefold() for template in custom(server_id)]
	if name.casefold() in (*taken, *BUILT_IN) :
		raise TemplateError(f"There already is a template called **{safe_name(name)}**.")
	if len(taken) >= MAX_TEMPLATES :
		raise TemplateError(f"A server can have {MAX_TEMPLATES} templates of its own. Delete one first.")
	return name


def from_channel(channel: discord.abc.GuildChannel) -> tuple[Entries, int] :
	"""A channel's overrides as a template, and how many were left out: those of members, and past the limit."""
	entries = {Entry(EVERYONE) if target.id == channel.guild.id else Entry(ONE_ROLE, target.id) : override
	           for target, override in Overrides.read(channel).items() if target.kind == ROLE and override}
	kept = dict(list(entries.items())[:MAX_ENTRIES])
	return kept, sum(bool(override) for override in Overrides.read(channel).values()) - len(kept)


def save(member: discord.Member, name: str, entries: Entries, template_id: int | None = None) -> None :
	"""Saves a new template, or a new version of an existing one. Raises TemplateError.

	Nobody can save a template that allows more than they have on the server: someone with more could apply it later
	without noticing.
	"""
	entries = {entry : override for entry, override in entries.items() if override}
	if not entries :
		raise TemplateError("The template is still empty: pick who it's for and which permissions they get.")
	if len(entries) > MAX_ENTRIES :
		raise TemplateError(f"A template can have {MAX_ENTRIES} roles.")
	held = member.guild_permissions
	allowed = 0
	for override in entries.values() :
		allowed |= override.allow
	if not held.administrator and allowed & ~held.value :
		names = ", ".join(humanize_permission(name) for name in Overrides.names_of(allowed & ~held.value))
		raise TemplateError(f"You can't allow permissions you don't have yourself: {names}.")
	if template_id is None :
		PermissionTemplateTransactions().add(member.guild.id, check_new(member.guild.id, name), _dump(entries), member.id)
	elif not PermissionTemplateTransactions().update(member.guild.id, template_id, _dump(entries)) :
		raise TemplateError("That template was deleted meanwhile.")


def delete(server_id: int, name: str) -> str :
	"""Deletes the server's own template and returns its name. Channels it was applied to stay as they are."""
	template = get(server_id, name)
	PermissionTemplateTransactions().remove(server_id, template.id)
	return template.name


def _dump(entries: Entries) -> str :
	return json.dumps([{"for" : entry.kind, "role" : str(entry.role_id), "allow" : str(override.allow),
	                    "deny" : str(override.deny)} for entry, override in entries.items()])


def _load(text: str) -> Entries :
	return {Entry(item["for"], int(item["role"])) : Override(int(item["allow"]), int(item["deny"]))
	        for item in json.loads(text)}
