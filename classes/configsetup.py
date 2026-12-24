"""The permission check: `/config permissioncheck` and the dashboard (runbook items 11-2 and 14-6).

AgeVerifier's audits from its classes/configsetup.py: the same answer for the dashboard, the same marks and the same steps
to fix things. What is checked comes from a registry (classes/kernel/PermissionChecks.py), so each module brings its own.
Added: the bot's server-wide permissions, and the roles that have dangerous permissions with how many members have each.

Nobody may learn about a channel they can't see. Every result is made for certain people, its `viewers`: what is about a
channel that one of them can't see is only counted. In Discord that is whoever asked. The dashboard doesn't always say
who asks, and then it's everyone who can open it: the members with Manage Server.

It only reads what the bot has in memory, and changes nothing.
"""
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

import discord

# Registers every module's checks.
import classes.permissions.ModuleChecks  # noqa: F401
from classes.kernel import Modules, PermissionChecks
from classes.kernel.ConfigData import ConfigData
from classes.kernel.PermissionChecks import CHANNEL, MISSING, NOT_SET, OK, ROLE, SERVER, Check
from classes.permissions.Dangerous import PowerfulRole, powerful_roles
from classes.permissions.Roles import safe_name
from classes.safety import Alerts
from classes.support.PermissionNotice import DISCORD_PERMISSIONS_DOCS, PERMISSIONS_DOCS, describe_permission
from classes.templating import fit
from project.data import BOT_NAME
from resources.configs.ConfigMapping import ConfigMapping

GREEN, RED = 0x00ff00, 0xff0000
NO_PINGS = discord.AllowedMentions.none()
# Discord's limits are 25 fields, 256 characters in a field's name, 1024 in its text and 6000 in one message.
MAX_FIELDS, MAX_NAME, MAX_VALUE, MAX_EMBED = 24, 256, 1024, 5500
# More problems than this are only counted.
MAX_ISSUES = 60
# With more readers, a log channel isn't a staff channel.
MAX_READERS = 200

ANY_MENTION = re.compile(r"<(#|@&)(\d+)>")
RERUN_STEP = "Re-run this check afterwards to confirm everything is green."
Fields = list[tuple[str, str]]


@dataclass
class Audit :
	"""Everything the check found that these viewers may know."""
	guild: discord.Guild
	# Per module; `checks` has what modules share only once.
	per_module: list[Check] = field(default_factory=list)
	# Problems about channels that one of the viewers can't see, per module.
	hidden: dict[str, int] = field(default_factory=dict)
	powerful: list[PowerfulRole] = field(default_factory=list)

	@cached_property
	def checks(self) -> list[Check] :
		return PermissionChecks.merged(self.per_module)

	def of(self, kind: str) -> list[Check] :
		return [check for check in self.checks if check.kind == kind]

	def issues(self, kind: str | None = None) -> list[Check] :
		return [check for check in self.checks if check.is_issue and kind in (None, check.kind)]

	@property
	def issue_count(self) -> int :
		return len(self.issues()) + sum(self.hidden.values())


# == Looking ==

def audit(guild: discord.Guild, viewers: Iterable[discord.Member]) -> Audit :
	viewers = list(viewers)
	seen: dict[int, bool] = {}
	found = Audit(guild, powerful=powerful_roles(guild))
	for check in PermissionChecks.run(guild) :
		if all(_all_see(guild, channel_id, viewers, seen) for channel_id in check.channel_ids()) :
			found.per_module.append(check)
		elif check.is_issue :
			found.hidden[check.module] = found.hidden.get(check.module, 0) + 1
	return found


def _all_see(guild: discord.Guild, channel_id: int, viewers: list[discord.Member], seen: dict[int, bool]) -> bool :
	"""Whether every viewer can see the channel. One that is gone, or was never this server's, has nothing to hide."""
	if channel_id not in seen :
		channel = guild.get_channel_or_thread(channel_id)
		seen[channel_id] = channel is None or (bool(viewers) and all(_sees(viewer, channel) for viewer in viewers))
	return seen[channel_id]


def _sees(member: discord.Member, channel: PermissionChecks.Channel) -> bool :
	if isinstance(channel, discord.Thread) :
		if channel.parent is None :
			return False
		held = channel.permissions_for(member)
		return held.view_channel and (not channel.is_private() or held.manage_threads or channel.owner_id == member.id)
	return channel.permissions_for(member).view_channel


def dashboard_users(guild: discord.Guild, user_id: int | None = None) -> list[discord.Member] :
	"""Who sees the answer on the dashboard: this member, or everyone who can open it."""
	if user_id and (member := guild.get_member(user_id)) :
		return [member]
	found = {member for role in guild.roles if role.permissions.manage_guild or role.permissions.administrator
	         for member in role.members if not member.bot}
	return list(found | ({guild.owner} if guild.owner else set()))


# == For the dashboard ==

def audit_permissions(guild: discord.Guild, user_id: int | None = None) -> dict :
	"""The permission check as data, with AgeVerifier's keys. `hidden_issues` are counted in `issue_count` too."""
	found = audit(guild, dashboard_users(guild, user_id))
	missing = [perm for check in found.issues(SERVER) for perm in check.missing]
	return {
		"guild"           : {"id" : str(guild.id), "name" : guild.name},
		"ok"              : not found.issue_count,
		"issue_count"     : found.issue_count,
		"hidden_issues"   : sum(found.hidden.values()),
		"complete"        : True,
		"not_checked"     : [],
		"server"          : {"ok"     : not found.issues(SERVER), "missing" : [describe_permission(perm) for perm in missing],
		                     "checks" : [_as_data(guild, check) for check in found.of(SERVER)]},
		"channels"        : {"ok"        : not found.issues(CHANNEL) and not found.hidden,
		                     "checks"    : [_channel_data(guild, check) for check in found.of(CHANNEL)],
		                     "fix_steps" : fix_steps(guild, found.issues(CHANNEL))},
		"roles"           : _roles_data(guild, found),
		"dangerous_roles" : [_powerful_data(guild, role) for role in found.powerful],
		"docs"            : {"forummanager" : PERMISSIONS_DOCS, "discord" : DISCORD_PERMISSIONS_DOCS},
	}


def _as_data(guild: discord.Guild, check: Check) -> dict :
	return {"key"      : check.key, "title" : check.title, "module" : Modules.get(check.module).label,
	        "optional" : check.optional, "status" : check.status, "message" : without_mentions(guild, check.text)}


def _channel_data(guild: discord.Guild, check: Check) -> dict :
	return {**_as_data(guild, check), "channel_id" : str(check.channel.id) if check.channel else None,
	        "channel_name" : check.channel.name if check.channel else None,
	        "missing"      : [describe_permission(perm) for perm in check.missing]}


def _roles_data(guild: discord.Guild, found: Audit) -> dict :
	granted = guild.me.guild_permissions.manage_roles
	checks = [{**_as_data(guild, check), "type" : "role",
	           "roles" : [{"id"     : str(check.role.id), "name" : check.role.name, "status" : check.status,
	                       "message" : without_mentions(guild, check.text)}] if check.role else []}
	          for check in found.of(ROLE)]
	return {
		"ok"           : not found.issues(ROLE),
		"manage_roles" : {**describe_permission("manage_roles"), "granted" : granted,
		                  "message" : "I can give and take roles" if granted else "I can't give or take roles"},
		"top_role"     : {"id" : str(guild.me.top_role.id), "name" : guild.me.top_role.name},
		"checks"       : checks,
		"fix_steps"    : fix_steps(guild, found.issues(ROLE)),
	}


def _powerful_data(guild: discord.Guild, found: PowerfulRole) -> dict :
	return {"id"          : str(found.role.id), "name" : found.role.name, "members" : found.members,
	        "permissions" : [describe_permission(perm) for perm in found.permissions],
	        "message"     : without_mentions(guild, found.text)}


def without_mentions(guild: discord.Guild, text: str) -> str :
	"""For the website and DMs, where Discord can't show them."""

	def name(match: re.Match) -> str :
		found_id = int(match[2])
		found = guild.get_role(found_id) if match[1] == "@&" else guild.get_channel_or_thread(found_id)
		if found is None :
			return match[0]
		return f"{'' if match[1] == '@&' else '#'}{found.name}"

	return ANY_MENTION.sub(name, text)


# == How to fix it ==

def fix_steps(guild: discord.Guild, issues: list[Check]) -> list[str] :
	"""Steps for the permissions that are missing. Other problems name their own fix."""
	if not issues :
		return []
	role = safe_name(guild.self_role.name if guild.self_role else BOT_NAME)
	steps = []
	if any(check.status == MISSING and check.kind == CHANNEL for check in issues) :
		steps += [f"Open the channel → **Edit Channel → Permissions**, add the **{role}** role, and enable the missing "
		          f"permissions.", f"Or grant them server-wide: **Server Settings → Roles → {role}**."]
	elif any(check.status == MISSING for check in issues) :
		steps.append(f"Enable the missing permissions in **Server Settings → Roles → {role}**.")
	if any(check.status != MISSING for check in issues) :
		steps.append("For the other problems, do what is written with them.")
	return [*steps, RERUN_STEP]


# == In Discord ==

def embeds(found: Audit, *, mentions: bool = True) -> list[discord.Embed] :
	"""The report, as one embed per message. The problems come first; what is fine is only counted."""
	pages = [("Permissions Check (server)", [*_modules(found), *_server(found)]),
	         ("Permissions Check (channels)", _section(found, CHANNEL)),
	         ("Permissions Check (roles)", [*_section(found, ROLE), *_powerful(found)])]
	made = [embed for title, fields in pages if fields for embed in _split(found, title, fields, mentions)]
	made[0].description = f"Checking what I need in **{safe_name(found.guild.name)}** for the modules that are on:"
	return made


def _modules(found: Audit) -> Fields :
	lines = []
	for name, module in Modules.REGISTRY.items() :
		checks = [check for check in found.per_module if check.module == name]
		problems = sum(check.is_issue for check in checks) + found.hidden.get(name, 0)
		if checks or problems :
			lines.append(f"{'❌' if problems else '✅'} **{module.label}**: "
			             + (f"{problems} problem{'' if problems == 1 else 's'}" if problems else "all good"))
	fields = _blocks("Modules", lines)
	if hidden := sum(found.hidden.values()) :
		fields.append(("Channels you can't see", f"❌ {hidden} problem{'' if hidden == 1 else 's'} in channels that not everyone "
		                                         f"who reads this can see. Someone who can see every channel gets the details "
		                                         f"with `/config permissioncheck`."))
	return fields


def _server(found: Audit) -> Fields :
	issues = found.issues(SERVER)
	unused = [check for check in found.of(SERVER) if check.optional and check.status != OK]
	return [*_blocks("Missing on the server", [f"❌ **{check.title}**: {check.text}" for check in issues]),
	        *_blocks("Only needed for what is off now", [f"⚪ **{check.title}**: {check.text}" for check in unused]),
	        *_steps(found, issues)]


def _section(found: Audit, kind: str) -> Fields :
	"""A field for each problem, and what is optional together in one field per subject."""
	issues = found.issues(kind)
	fields = [(f"{safe_name(check.title)}" + (f" (`{check.key}`)" if check.key else ""), f"❌ {check.text}")
	          for check in issues[:MAX_ISSUES]]
	if len(issues) > MAX_ISSUES :
		fields.append(("More problems", f"❌ And {len(issues) - MAX_ISSUES} more. Fix these first, then run the check again."))
	fields += _steps(found, issues)
	optional: dict[str, list[str]] = {}
	for check in found.of(kind) :
		if check.optional and check.status == NOT_SET :
			optional.setdefault("Optional, not set", []).append(f"⚪ {safe_name(check.title)}: {check.text}")
		elif check.optional and check.status != OK :
			optional.setdefault(f"{safe_name(check.title)}: good to know", []).append(f"⚠️ {check.text}")
	for name, lines in optional.items() :
		rest = [f"… and {len(lines) - 15} more"] if len(lines) > 15 else []
		fields += _blocks(name, [*lines[:15], *rest])
	return fields


def _powerful(found: Audit) -> Fields :
	return _blocks("Roles that can do damage",
	               ["Check that each of them still needs this.", *(f"- {role.text}" for role in found.powerful)]
	               if found.powerful else [])


def _steps(found: Audit, issues: list[Check]) -> Fields :
	return _blocks("How to fix", [f"{i}. {step}" for i, step in enumerate(fix_steps(found.guild, issues), start=1)])


def _blocks(name: str, lines: list[str]) -> Fields :
	"""The lines in as many fields as they need."""
	blocks: list[str] = []
	for line in (fit(line, MAX_VALUE) for line in lines) :
		if blocks and len(blocks[-1]) + 1 + len(line) <= MAX_VALUE :
			blocks[-1] += f"\n{line}"
		else :
			blocks.append(line)
	return [(name if number == 1 else f"{name} ({number})", block) for number, block in enumerate(blocks, start=1)]


def _split(found: Audit, title: str, fields: Fields, mentions: bool) -> list[discord.Embed] :
	made: list[discord.Embed] = []
	for name, value in fields :
		if not mentions :
			value = without_mentions(found.guild, value)
		name, value = fit(name, MAX_NAME), fit(value, MAX_VALUE)
		if not made or len(made[-1].fields) >= MAX_FIELDS or len(made[-1]) + len(name) + len(value) > MAX_EMBED :
			made.append(discord.Embed(title=title if not made else f"{title}, continued", colour=RED if found.issue_count else GREEN))
		made[-1].add_field(name=name, value=value, inline=False)
	return made


# == Asked for on the dashboard ==

async def check_and_report(guild: discord.Guild) -> bool :
	"""Posts the check in the moderation log, or else sends it to the owner; never in a channel that others read. Runs in
	the queue and never raises. Returns whether it arrived."""
	try :
		where, viewers = _staff_channel(guild), []
		if where is not None :
			viewers = [member for member in where.members if not member.bot]
		if 0 < len(viewers) <= MAX_READERS and await _send(where, embeds(audit(guild, viewers))) :
			return True
		owner = await Alerts.owner_of(guild)
		if owner is not None and await _send(owner, embeds(audit(guild, [owner]), mentions=False)) :
			return True
		logging.info(f"Nowhere to post the permission check in {guild.id}")
	except Exception as e :
		logging.error(f"The permission check failed in {guild.id}: {type(e).__name__}", exc_info=True)
	return False


def _staff_channel(guild: discord.Guild) -> discord.TextChannel | None :
	value = str(ConfigData().get_guild(guild.id).get(ConfigMapping.AUTOMOD_LOG) or "")
	channel = guild.get_channel(int(value)) if value.isdecimal() else None
	if not isinstance(channel, discord.TextChannel) or channel.permissions_for(guild.default_role).view_channel :
		return None
	held = channel.permissions_for(guild.me)
	return channel if held.view_channel and held.send_messages and held.embed_links else None


async def _send(where: discord.abc.Messageable, report: list[discord.Embed]) -> bool :
	try :
		for embed in report :
			await where.send(embed=embed, allowed_mentions=NO_PINGS)
	except discord.HTTPException as e :
		logging.info(f"The permission check couldn't be sent: {type(e).__name__}")
		return False
	return True
