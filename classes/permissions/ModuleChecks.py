"""What each module needs for the permission check (/config permissioncheck, runbook item 11-2).

One function per module, registered with classes/kernel/PermissionChecks.py. They ask the checks the modules already use
when something is set up, so this list and the commands never disagree. Nothing here talks to Discord.
"""
from collections.abc import Iterator

import discord

from classes.analytics import Digest
from classes.automod import Rules
from classes.automod.rules import Action
from classes.boosts import CustomRoles, Perks, ReadyRoles, ThankYou
from classes.engagement import Counting, Starboard, Suggestions
from classes.feeds import Feeds, Posting
from classes.kernel import Modules, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.PermissionChecks import CHANNEL, ERROR, NOT_SET, ROLE, SERVER, Check, channel, checks_for, \
	given, picked, role_setting, said, server, setting
from classes.kernel.AccessControl import AccessControl
from classes.logging.LogRouter import CHANNEL_KEYS, LogCategory, LogRouter
from classes.moderation import Cases
from classes.networks import Announcements, Networks, RoleSync
from classes.permissions.Roles import automatic_role_problem, safe_name
from classes.roles import RolePanels, RolePicks
from classes.safety import AntiNuke, Lockdown, RaidDetection, Settings
from classes.staffmode import Checks as StaffModeChecks
from classes.support.PermissionNotice import CORE_GUILD_PERMISSIONS, describe_permission
from classes.tickets import Panels, TranscriptSettings
from classes.utility import LockSchedules, Sticky
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from database.transactions.AutoresponderTransactions import AutoresponderTransactions
from database.transactions.CountingTransactions import CountingTransactions
from database.transactions.FeedTransactions import FeedTransactions
from database.transactions.ForumTagRuleTransactions import ForumTagRuleTransactions
from database.transactions.ForumTransactions import ForumTransactions
from database.transactions.KeepAliveTransactions import KeepAliveTransactions
from database.transactions.RolePanelTransactions import RolePanelTransactions
from database.transactions.RoleSyncTransactions import RoleSyncTransactions
from database.transactions.TicketTransactions import TicketTransactions
from resources.configs.ConfigMapping import ConfigMapping

POST = ["view_channel", "send_messages"]
LOG = [*POST, "embed_links", "attach_files"]
FORUM = ["view_channel", "read_message_history", "send_messages_in_threads", "embed_links", "manage_messages",
         "manage_threads"]
KEEP_OPEN = ["view_channel", "manage_threads"]
ANSWER = [*POST, "read_message_history"]


def _embed(needs: list[str], embed_id: int | None) -> list[str] :
	return [*needs, "embed_links"] if embed_id else needs


def _moderation_log(guild: discord.Guild) -> Check :
	"""Shared by three modules; the check shows it once."""
	return setting(guild, "Moderation log", ConfigMapping.AUTOMOD_LOG, LOG, "/config channels")


@checks_for("CORE")
def core(guild: discord.Guild) -> Iterator[Check] :
	for name in CORE_GUILD_PERMISSIONS :
		yield server(guild, name, describe_permission(name)["reason"])


@checks_for(Modules.FORUMS)
def forums(guild: discord.Guild) -> Iterator[Check] :
	config = ConfigData()
	late = False
	for row in ForumTransactions().get_all(guild.id) :
		forum = guild.get_channel(row.id)
		if not isinstance(forum, discord.ForumChannel) or config.is_ignored(forum) :
			continue
		late = late or bool(row.sla_hours)
		title = f"Forum {forum.name}"
		yield channel(title, forum, FORUM)
		if row.solved_tag_id and forum.get_tag(row.solved_tag_id) is None :
			yield said(title, f"The solved tag of {forum.mention} was deleted. Pick another one with `/forum solved`.",
			           channel=forum)
		if row.nudge_enabled and row.stale_tag_id and forum.get_tag(row.stale_tag_id) is None :
			yield said(title, f"The stale tag of {forum.mention} was deleted. Pick another one with `/forum nudge`.",
			           channel=forum)
		for rule in ForumTagRuleTransactions().for_forum(row.id, "alert") :
			yield from _tag_alert(guild, forum, rule)
	yield setting(guild, "Late replies", ConfigMapping.FORUM_SLA_CHANNEL, POST, "/config channels", required=late)
	yield setting(guild, "Clean-up log", ConfigMapping.CLEANUP_LOG, LOG, "/config channels")
	if config.get_toggle(guild.id, ConfigMapping.PING_ON_THREAD, "ENABLED", "DISABLED") :
		yield setting(guild, "New posts", ConfigMapping.PING_ON_THREAD_CHANNEL, POST, "/config channels", required=True)
		yield from role_setting(guild, "New posts", ConfigMapping.PING_ON_THREAD_ROLE, "/config roles")
	yield from role_setting(guild, "Forum helpers", ConfigMapping.FORUM_HELPER_ROLE, "/config roles")
	for kept in KeepAliveTransactions().for_server(guild.id) :
		if where := guild.get_channel_or_thread(kept.target_id) :  # an archived thread isn't in memory
			yield channel(f"Keep-alive {where.name}", where, KEEP_OPEN)


def _tag_alert(guild: discord.Guild, forum: discord.ForumChannel, rule) -> Iterator[Check] :
	"""Where a tag alert goes: a channel, or else the post itself. The title doesn't name the forum: who can see the alert
	channel can't always see that."""
	where = guild.get_channel(rule.alert_channel) if rule.alert_channel else None
	if where is not None :
		yield channel("Tag alerts", where, POST)
	gone = [what for what, stored, found in (("channel", rule.alert_channel, where),
	                                         ("role", rule.alert_role, guild.get_role(rule.alert_role or 0)))
	        if stored and found is None]
	if gone :
		yield said("Tag alerts", f"The {' and '.join(gone)} of alert {rule.id} in {forum.mention} no longer exists. Make the "
		                         f"alert again with `/forum tagrule`.", channel=forum)


@checks_for(Modules.AUTOMOD)
def automod(guild: discord.Guild) -> Iterator[Check] :
	for row in AutoModRuleTransactions().for_server(guild.id) :
		if row.enabled and row.action in set(Action) :
			for name in Rules.needed_for(row.action) :
				yield server(guild, name, f"carry out your automod rules, such as {Rules.title(row)}")
	yield _moderation_log(guild)
	if Modules.is_enabled(guild.id, Modules.FORUMS) :
		yield setting(guild, "Forum warnings", ConfigMapping.AUTOMOD_WARN_LOG, LOG, "/config channels")


@checks_for(Modules.SAFETY)
def safety(guild: discord.Guild) -> Iterator[Check] :
	antinuke, raids = AntiNuke.is_on(guild.id), RaidDetection.is_on(guild.id)
	kicks = antinuke and any(AntiNuke.limit_of(guild.id, threat)
	                         and AntiNuke.response_to(guild.id, threat) == AntiNuke.Response.KICK for threat in AntiNuke.WATCHED)
	# Panic mode can always be used, so what locks channels is always needed.
	unused = {name for name, used in (("view_audit_log", antinuke), ("kick_members", kicks), ("moderate_members", raids))
	          if not used}
	for name, why in Settings.NEEDED.items() :
		yield server(guild, name, why, optional=name in unused)
	if still_open := Lockdown.still_open(guild) :
		yield Check(SERVER, "Locked channels", ERROR,
		            f"Members keep {', '.join(f'**{name}**' for name in still_open)} in a locked channel, because I can't take a "
		            f"permission away that I don't have. Give my role these permissions.")
	yield setting(guild, "Safety alerts", ConfigMapping.SAFETY_ALERT_CHANNEL, POST, "/safety alerts")
	if antinuke :
		for role in AntiNuke.out_of_reach(guild) :
			yield Check(ROLE, "Anti-nuke", ERROR, f"I can't take {role.mention} away in an attack, because my own role isn't above "
			                                      f"it. Drag my role higher in **Server Settings → Roles**.", role=role)
	yield from _lockable(guild, raids)
	yield from StaffModeChecks.checks(guild)


def _lockable(guild: discord.Guild, raids: bool) -> Iterator[Check] :
	"""Channels that couldn't be locked. In a raid that is what the server counts on; for panic mode it's good to know."""
	in_raid = RaidDetection.channels(guild) if raids else []
	if raids and not in_raid :
		yield Check(CHANNEL, "Raid detection", NOT_SET,
		            "No channels are picked, so in a raid I only pause the invites. Pick them with `/raid channel`.")
	known = set()
	for where, why in Lockdown.problems(guild, in_raid) :
		known.add(where.id)
		yield said("Raid detection", f"I can't lock {where.mention}: {why}", channel=where)
	for where, why in Lockdown.problems(guild, guild.channels) :
		if where.id not in known :
			yield said("Panic mode", f"I can't lock {where.mention}: {why}", channel=where, optional=True)


@checks_for(Modules.LOGGING)
def logs(guild: discord.Guild) -> Iterator[Check] :
	yield server(guild, "view_audit_log", "say in the logs who did something")
	if not any(LogRouter.channel_for(guild.id, category) for category in LogCategory) :
		yield Check(CHANNEL, "Logs", NOT_SET, "No log channel is picked, so nothing is logged. Pick one with `/logging channel`.")
	yield setting(guild, "Logs", ConfigMapping.LOG_CHANNEL, LOG, "/logging channel")
	for category, key in CHANNEL_KEYS.items() :
		if category == LogCategory.MODERATION :
			yield _moderation_log(guild)
		else :
			yield setting(guild, f"Log of {category.value.replace('_', ' ')}", key, LOG, "/logging channel")


@checks_for(Modules.MODERATION)
def moderation(guild: discord.Guild) -> Iterator[Check] :
	for name in Cases.BOT_PERMISSIONS.values() :
		yield server(guild, name, describe_permission(name)["reason"])
	yield _moderation_log(guild)
	for group in StaffScopes.groups(guild.id) :
		if guild.get_role(group.role_id) is None :
			yield Check(ROLE, "Staff groups", ERROR, f"A role with the staff group **{safe_name(group.name)}** was deleted. Give the "
			                                         f"group to another role with `/staff group add`.")


@checks_for(Modules.ROLES)
def roles(guild: discord.Guild) -> Iterator[Check] :
	yield server(guild, "manage_roles", "give members the roles they pick")
	for panel in RolePanelTransactions().for_server(guild.id) :
		title = f"Role panel {panel.title}"
		if panel.message_id :
			yield picked(guild, title, panel.channel_id, RolePanels.POST_PERMISSIONS, "/rolepanel post")
		for option in RolePanelTransactions().options(panel.id) :
			yield given(guild, title, option.role_id, RolePicks.panel_problem, "/rolepanel role")
		if panel.required_role_id and guild.get_role(panel.required_role_id) is None :
			yield Check(ROLE, title, ERROR, "The role that members need for this panel was deleted. Change it with "
			                                "`/rolepanel edit`.")


@checks_for(Modules.AUTOMATION)
def automation(guild: discord.Guild) -> Iterator[Check] :
	"""An autoresponder without channels works everywhere it can; what it needs is in the server's own list."""
	for row in AutoresponderTransactions().for_server(guild.id) :
		for channel_id in row.channel_ids if row.enabled else () :
			if where := guild.get_channel_or_thread(channel_id) :
				needs = _embed(ANSWER, row.embed_id)
				if isinstance(where, discord.ForumChannel) :
					needs = ["send_messages_in_threads" if name == "send_messages" else name for name in needs]
				yield channel(f"Autoresponder {row.name}", where, needs)


@checks_for(Modules.ENGAGEMENT)
def engagement(guild: discord.Guild) -> Iterator[Check] :
	for row in CountingTransactions().for_server(guild.id) :
		if where := guild.get_channel(row.channel_id) :
			yield channel(f"Counting {where.name}", where, Counting.PERMISSIONS)
		if row.ruined_role_id :
			yield server(guild, "manage_roles", "give the role for ruining the count")
			yield given(guild, "Counting", row.ruined_role_id, RolePicks.panel_problem, "/counting settings")
	if forum_id := Suggestions.forum_id(guild.id) :
		yield picked(guild, "Suggestions", forum_id, Suggestions.PERMISSIONS, "/suggestion setup")
		forum = guild.get_channel(forum_id)
		if isinstance(forum, discord.ForumChannel) and (tags := Suggestions.missing_tags(forum)) :
			yield said("Suggestions", f"{forum.mention} has no tag for: {', '.join(tag.label for tag in tags)}. Run "
			                          f"`/suggestion setup` again to add them.", channel=forum, optional=True)
	if board := Starboard.settings(guild.id) :
		yield picked(guild, "Starboard", board.channel_id, Starboard.PERMISSIONS, "/starboard setup")


@checks_for(Modules.BOOSTS)
def boosts(guild: discord.Guild) -> Iterator[Check] :
	for role in Perks.roles(guild) + ReadyRoles.roles(guild) :
		yield server(guild, "manage_roles", "give boosters their roles")
		yield given(guild, "Booster roles", role.id, automatic_role_problem, "/boost setup")
	if channel_id := ThankYou.channel_id(guild.id) :
		yield picked(guild, "Boost messages", channel_id, _embed(POST, ThankYou.embed_id(guild.id)), "/boost setup")
	for why in CustomRoles.anchor_problems(guild) :
		yield Check(ROLE, "Booster roles", ERROR, why)


@checks_for(Modules.ANALYTICS)
def analytics(guild: discord.Guild) -> Iterator[Check] :
	if channel_id := Digest.channel_id(guild.id) :
		yield picked(guild, "Weekly digest", channel_id, Digest.PERMISSIONS, "/digest channel")


@checks_for(Modules.TICKETS)
def tickets(guild: discord.Guild) -> Iterator[Check] :
	for kind in TicketTransactions().types(guild.id) :
		yield said(f"Tickets {kind.name}", Panels.problem_of(guild, kind), channel=guild.get_channel(kind.parent_id))
	for panel in TicketTransactions().panels(guild.id) :
		if panel.message_id :
			yield picked(guild, f"Ticket panel {panel.id}", panel.channel_id, Panels.POST_PERMISSIONS, "/ticket panel post")
	if TranscriptSettings.switched_on(guild.id) and (why := TranscriptSettings.why_waiting(guild.id)) :
		yield said("Storing ticket transcripts", why)
	if TranscriptSettings.available() and (where := TranscriptSettings.channel_of(guild)) :
		yield said("Ticket transcripts", TranscriptSettings.channel_problem(where), channel=where)


@checks_for(Modules.FEEDS)
def feeds(guild: discord.Guild) -> Iterator[Check] :
	for row in FeedTransactions().for_server(guild.id) :
		title, where = f"Feed {row.name}", guild.get_channel(row.channel_id)
		why = Posting.problem(guild, row.channel_id)
		yield said(title, why[1][0].upper() + why[1][1:] if why else None, channel=where)
		if where and row.role_id and (warning := Feeds.ping_warning(where, guild.get_role(row.role_id))) :
			yield said(title, warning.strip().removeprefix("⚠️ "), channel=where)


@checks_for(Modules.UTILITY)
def utility(guild: discord.Guild) -> Iterator[Check] :
	for row in Sticky.for_guild(guild) :
		if where := guild.get_channel(row.channel_id) :
			yield channel(f"Sticky message {where.name}", where, _embed(Sticky.PERMISSIONS, row.embed_id))
	locked = [guild.get_channel(row.channel_id) for row in LockSchedules.for_guild(guild) if row.enabled]
	for where, why in Lockdown.problems(guild, filter(None, locked)) :
		yield said("Lock schedules", f"I can't lock {where.mention}: {why}", channel=where)
	if ConfigData().get_toggle(guild.id, ConfigMapping.AFK_NICKNAME) :
		yield server(guild, "manage_nicknames", "put [AFK] in front of the names of members who are away")


@checks_for(Modules.NETWORKS)
def networks(guild: discord.Guild) -> Iterator[Check] :
	network = Networks.network_of(guild)
	if network is not None and not AccessControl().is_premium(network.home_server_id) :
		yield said("Server network", "The network is paused: its home server has no premium.", optional=True)
	if why := RoleSync.verified_problem(guild) :
		yield Check(ROLE, "Verified role", ERROR, why, ConfigMapping.NETWORK_VERIFIED_ROLE)
	if network is not None :
		yield setting(guild, "Network announcements", ConfigMapping.NETWORK_ANNOUNCE_CHANNEL, Announcements.PERMISSIONS,
		              "/network channel")
	pairs = RoleSyncTransactions().for_network(network.id) if network else []
	for pair in pairs :
		if pair.target_server_id == guild.id :
			yield server(guild, "manage_roles", "give members the roles of the server network")
			yield given(guild, "Synced role", pair.target_role_id, RoleSync.target_problem, "/network rolesync add")
	if network and network.home_server_id == guild.id and RoleSync.any_problem(guild, pairs) :
		# Without names: who runs this check may not know the other servers.
		yield Check(ROLE, "Role sync", ERROR, "I can't sync some roles to other servers in the network. The server owner sees "
		                                      "which with `/network rolesync list`.")
