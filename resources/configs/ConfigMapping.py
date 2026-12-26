# Cleanup:
# CLEANUPLEFT
# CLEANUPDAYS
# CLEANUPREGEX (regex goes in extra)
from enum import StrEnum
from project.data import BOT_NAME


class ConfigMapping(StrEnum) :
	"""The config keys: one source of truth, so a typo in a key name fails loudly."""

	# === Automod ===
	AUTOMOD_LOG = "AUTOMOD_LOG"
	AUTOMOD_WARN_LOG = "AUTOMOD_WARN_LOG"

	# === Cleanup ===
	CLEANUP_ENABLED = "CLEANUP_ENABLED"
	CLEANUP_LOG = "CLEANUP_LOG"

	# === Restore Threads ===
	RESTORE_ARCHIVED = "RESTORE_ARCHIVED"

	# === Log Changes ===
	LOG_CHANGES = "LOG_CONFIG_CHANGES"
	CHANGE_LOG_CHANNEL = "CHANGES_LOG"

	# === Threads ===
	PING_ON_THREAD = "PING_ON_THREAD"
	PING_ON_THREAD_ROLE = "PING_ON_THREAD_ROLE"
	PING_ON_THREAD_CHANNEL = "PING_ON_THREAD_CHANNEL"

	# === Forum posts (section 02) ===
	FORUM_HELPER_ROLE = "FORUM_HELPER_ROLE"
	FORUM_SLA_CHANNEL = "FORUM_SLA_CHANNEL"

	# === Ignored channels ===
	# Comma-separated channel IDs, read and written through ConfigData's id-list helpers.
	IGNORED_CHANNELS = "IGNORED_CHANNELS"

	# === Module switches (classes/kernel/Modules.py; written by /modules, not /config) ===
	MODULE_FORUMS = "MODULE_FORUMS"
	MODULE_MODERATION = "MODULE_MODERATION"
	MODULE_LOGGING = "MODULE_LOGGING"
	MODULE_AUTOMATION = "MODULE_AUTOMATION"
	MODULE_ROLES = "MODULE_ROLES"
	MODULE_SAFETY = "MODULE_SAFETY"
	MODULE_UTILITY = "MODULE_UTILITY"
	MODULE_AUTOMOD = "MODULE_AUTOMOD"
	MODULE_ENGAGEMENT = "MODULE_ENGAGEMENT"
	MODULE_BOOSTS = "MODULE_BOOSTS"
	MODULE_ANALYTICS = "MODULE_ANALYTICS"
	MODULE_FEEDS = "MODULE_FEEDS"
	MODULE_TICKETS = "MODULE_TICKETS"
	MODULE_NETWORKS = "MODULE_NETWORKS"

	# === Logging (section 04; written by /logging) ===
	# The moderation and bot settings logs use AUTOMOD_LOG and CHANGES_LOG, which servers had before.
	LOG_CHANNEL = "LOG_CHANNEL"
	LOG_MESSAGES_CHANNEL = "LOG_MESSAGES_CHANNEL"
	LOG_MEMBERS_CHANNEL = "LOG_MEMBERS_CHANNEL"
	LOG_SERVER_CHANNEL = "LOG_SERVER_CHANNEL"
	LOG_VOICE_CHANNEL = "LOG_VOICE_CHANNEL"
	# Comma-separated IDs, like IGNORED_CHANNELS.
	LOG_IGNORED_CHANNELS = "LOG_IGNORED_CHANNELS"
	LOG_IGNORED_ROLES = "LOG_IGNORED_ROLES"
	LOG_IGNORED_USERS = "LOG_IGNORED_USERS"
	LOG_IGNORED_BOTS = "LOG_IGNORED_BOTS"

	# === Cases (section 03; written by /case) ===
	CASE_REASON_REQUIRED = "CASE_REASON_REQUIRED"
	CASE_DM_WARN = "CASE_DM_WARN"
	CASE_DM_TIMEOUT = "CASE_DM_TIMEOUT"
	CASE_DM_KICK = "CASE_DM_KICK"
	CASE_DM_WARN_TEXT = "CASE_DM_WARN_TEXT"
	CASE_DM_TIMEOUT_TEXT = "CASE_DM_TIMEOUT_TEXT"
	CASE_DM_KICK_TEXT = "CASE_DM_KICK_TEXT"

	# === Infraction points (section 03; written by /escalation) ===
	POINTS_WARN = "POINTS_WARN"
	POINTS_TIMEOUT = "POINTS_TIMEOUT"
	POINTS_KICK = "POINTS_KICK"

	# === Member standing (section 15; written by /standing) ===
	STANDING_PILLAR_DAYS = "STANDING_PILLAR_DAYS"
	STANDING_PILLAR_CLEAN_DAYS = "STANDING_PILLAR_CLEAN_DAYS"
	STANDING_PILLAR_CREDITS = "STANDING_PILLAR_CREDITS"
	STANDING_OUTSTANDING_DAYS = "STANDING_OUTSTANDING_DAYS"
	STANDING_OUTSTANDING_CLEAN_DAYS = "STANDING_OUTSTANDING_CLEAN_DAYS"
	STANDING_GOOD_DAYS = "STANDING_GOOD_DAYS"
	STANDING_GOOD_CLEAN_DAYS = "STANDING_GOOD_CLEAN_DAYS"
	STANDING_WATCH_POINTS = "STANDING_WATCH_POINTS"
	STANDING_WATCH_DAYS = "STANDING_WATCH_DAYS"
	STANDING_CONCERN_DAYS = "STANDING_CONCERN_DAYS"
	STANDING_REPEAT_ESCALATIONS = "STANDING_REPEAT_ESCALATIONS"
	STANDING_REPEAT_DAYS = "STANDING_REPEAT_DAYS"
	STANDING_BANWATCH = "STANDING_BANWATCH"

	# === Server time zone (section 13; read and written through classes/kernel/ServerTime.py) ===
	TIMEZONE = "TIMEZONE"

	# === AFK (section 13) ===
	AFK_NICKNAME = "AFK_NICKNAME"

	# === Safety (section 03; written by /safety, /antinuke, /panic and /raid) ===
	SAFETY_ALERT_CHANNEL = "SAFETY_ALERT_CHANNEL"
	PANIC_MAX_HOURS = "PANIC_MAX_HOURS"
	ANTINUKE_ENABLED = "ANTINUKE_ENABLED"
	ANTINUKE_LIMIT_CHANNEL_DELETE = "ANTINUKE_LIMIT_CHANNEL_DELETE"
	ANTINUKE_LIMIT_ROLE_DELETE = "ANTINUKE_LIMIT_ROLE_DELETE"
	ANTINUKE_LIMIT_KICK = "ANTINUKE_LIMIT_KICK"
	ANTINUKE_LIMIT_BAN = "ANTINUKE_LIMIT_BAN"
	ANTINUKE_LIMIT_WEBHOOK = "ANTINUKE_LIMIT_WEBHOOK"
	ANTINUKE_LIMIT_PRUNE = "ANTINUKE_LIMIT_PRUNE"
	ANTINUKE_LIMIT_GRANT = "ANTINUKE_LIMIT_GRANT"
	ANTINUKE_LIMIT_BOT_ADD = "ANTINUKE_LIMIT_BOT_ADD"
	ANTINUKE_RESPONSE_CHANNEL_DELETE = "ANTINUKE_RESPONSE_CHANNEL_DELETE"
	ANTINUKE_RESPONSE_ROLE_DELETE = "ANTINUKE_RESPONSE_ROLE_DELETE"
	ANTINUKE_RESPONSE_KICK = "ANTINUKE_RESPONSE_KICK"
	ANTINUKE_RESPONSE_BAN = "ANTINUKE_RESPONSE_BAN"
	ANTINUKE_RESPONSE_WEBHOOK = "ANTINUKE_RESPONSE_WEBHOOK"
	ANTINUKE_RESPONSE_PRUNE = "ANTINUKE_RESPONSE_PRUNE"
	ANTINUKE_RESPONSE_GRANT = "ANTINUKE_RESPONSE_GRANT"
	ANTINUKE_RESPONSE_BOT_ADD = "ANTINUKE_RESPONSE_BOT_ADD"
	RAID_ENABLED = "RAID_ENABLED"
	RAID_JOINS = "RAID_JOINS"
	RAID_JOIN_SECONDS = "RAID_JOIN_SECONDS"
	RAID_MESSAGES = "RAID_MESSAGES"
	RAID_TIMEOUT_MINUTES = "RAID_TIMEOUT_MINUTES"
	RAID_QUIET_MINUTES = "RAID_QUIET_MINUTES"
	RAID_PANIC = "RAID_PANIC"
	RAID_CHANNELS = "RAID_CHANNELS"
	# === Staff mode (section 17; written by /staffmode, read with its limits by classes/staffmode/Settings.py) ===
	STAFFMODE_ENABLED = "STAFFMODE_ENABLED"
	STAFFMODE_CHANNEL = "STAFFMODE_CHANNEL"
	# Comma-separated IDs, like IGNORED_CHANNELS: roles, members and channels.
	STAFFMODE_REQUESTERS = "STAFFMODE_REQUESTERS"
	STAFFMODE_APPROVERS = "STAFFMODE_APPROVERS"
	STAFFMODE_PROTECTED = "STAFFMODE_PROTECTED"
	STAFFMODE_APPROVAL = "STAFFMODE_APPROVAL"
	STAFFMODE_APPROVER_ROLE = "STAFFMODE_APPROVER_ROLE"
	STAFFMODE_WAITING_HOURS = "STAFFMODE_WAITING_HOURS"
	STAFFMODE_CAP = "STAFFMODE_CAP"
	STAFFMODE_CAP_MINUTES = "STAFFMODE_CAP_MINUTES"
	STAFFMODE_MAX_MINUTES = "STAFFMODE_MAX_MINUTES"
	STAFFMODE_PERMISSIONS = "STAFFMODE_PERMISSIONS"
	STAFFMODE_STRICT = "STAFFMODE_STRICT"
	# === Automod rules (section 03; written by /automod) ===
	AUTOMOD_RETENTION_DAYS = "AUTOMOD_RETENTION_DAYS"
	# === Engagement (section 08) ===
	SUGGESTION_FORUM = "SUGGESTION_FORUM"
	STARBOARD_CHANNEL = "STARBOARD_CHANNEL"
	STARBOARD_THRESHOLD = "STARBOARD_THRESHOLD"
	STARBOARD_EMOJI = "STARBOARD_EMOJI"
	# === Tickets (section 07; written by /modmail setup) ===
	MODMAIL_ANONYMOUS = "MODMAIL_ANONYMOUS"
	# Written by /ticket transcripts on, off and settings. On only counts together with the accepted terms (TranscriptTerms.py).
	TRANSCRIPTS_ENABLED = "TRANSCRIPTS_ENABLED"
	TRANSCRIPT_CHANNEL = "TRANSCRIPT_CHANNEL"
	TRANSCRIPT_DAYS = "TRANSCRIPT_DAYS"
	TRANSCRIPT_DM = "TRANSCRIPT_DM"
	# === Boosts (section 16; written by /boost setup) ===
	# Comma-separated role IDs.
	BOOST_PERK_ROLES = "BOOST_PERK_ROLES"
	BOOST_THANKS_CHANNEL = "BOOST_THANKS_CHANNEL"
	BOOST_THANKS_TEXT = "BOOST_THANKS_TEXT"
	# The ID of a saved embed.
	BOOST_THANKS_EMBED = "BOOST_THANKS_EMBED"
	BOOST_ROLE_ANCHOR = "BOOST_ROLE_ANCHOR"
	# Comma-separated role IDs: boosters pick one of these.
	BOOST_READY_ROLES = "BOOST_READY_ROLES"
	# On or off (the default): boosters can make a role of their own.
	BOOST_OWN_ROLES = "BOOST_OWN_ROLES"
	# === Analytics (section 09; written by /digest) ===
	DIGEST_CHANNEL = "DIGEST_CHANNEL"
	# === Server networks (section 18; written by /network) ===
	NETWORK_VERIFIED_ROLE = "NETWORK_VERIFIED_ROLE"
	NETWORK_ANNOUNCE_CHANNEL = "NETWORK_ANNOUNCE_CHANNEL"


channels = [
	ConfigMapping.AUTOMOD_LOG,
	ConfigMapping.AUTOMOD_WARN_LOG,
	ConfigMapping.CLEANUP_LOG,
	ConfigMapping.CHANGE_LOG_CHANNEL,
	ConfigMapping.PING_ON_THREAD_CHANNEL,
	ConfigMapping.FORUM_SLA_CHANNEL
]

toggles = [
	ConfigMapping.CLEANUP_ENABLED,
	ConfigMapping.RESTORE_ARCHIVED,
	ConfigMapping.LOG_CHANGES,
	ConfigMapping.PING_ON_THREAD,
	ConfigMapping.AFK_NICKNAME,
]

roles = [
	ConfigMapping.PING_ON_THREAD_ROLE,
	ConfigMapping.FORUM_HELPER_ROLE,

]

# Keys that hold a list of channel IDs rather than a single value.
channel_lists = [
	ConfigMapping.IGNORED_CHANNELS
]

# Set with /logging, not /config (whose menus hold 25 options for the whole bot).
log_channels = [
	ConfigMapping.LOG_CHANNEL,
	ConfigMapping.LOG_MESSAGES_CHANNEL,
	ConfigMapping.LOG_MEMBERS_CHANNEL,
	ConfigMapping.LOG_SERVER_CHANNEL,
	ConfigMapping.LOG_VOICE_CHANNEL
]
log_ignore_lists = [
	ConfigMapping.LOG_IGNORED_CHANNELS,
	ConfigMapping.LOG_IGNORED_ROLES,
	ConfigMapping.LOG_IGNORED_USERS,
	ConfigMapping.LOG_IGNORED_BOTS
]

# Set with /case and /escalation, not /config.
case_settings = [
	ConfigMapping.CASE_REASON_REQUIRED,
	ConfigMapping.CASE_DM_WARN,
	ConfigMapping.CASE_DM_TIMEOUT,
	ConfigMapping.CASE_DM_KICK,
	ConfigMapping.CASE_DM_WARN_TEXT,
	ConfigMapping.CASE_DM_TIMEOUT_TEXT,
	ConfigMapping.CASE_DM_KICK_TEXT,
	ConfigMapping.POINTS_WARN,
	ConfigMapping.POINTS_TIMEOUT,
	ConfigMapping.POINTS_KICK,
	ConfigMapping.STANDING_PILLAR_DAYS,
	ConfigMapping.STANDING_PILLAR_CLEAN_DAYS,
	ConfigMapping.STANDING_PILLAR_CREDITS,
	ConfigMapping.STANDING_OUTSTANDING_DAYS,
	ConfigMapping.STANDING_OUTSTANDING_CLEAN_DAYS,
	ConfigMapping.STANDING_GOOD_DAYS,
	ConfigMapping.STANDING_GOOD_CLEAN_DAYS,
	ConfigMapping.STANDING_WATCH_POINTS,
	ConfigMapping.STANDING_WATCH_DAYS,
	ConfigMapping.STANDING_CONCERN_DAYS,
	ConfigMapping.STANDING_REPEAT_ESCALATIONS,
	ConfigMapping.STANDING_REPEAT_DAYS,
	ConfigMapping.STANDING_BANWATCH,
]

# Set with /automod, not /config.
automod_settings = [
	ConfigMapping.AUTOMOD_RETENTION_DAYS,
]

# One value for the whole server, each with its own /config command.
server_settings = [
	ConfigMapping.TIMEZONE,
]

# Set with /safety, /antinuke, /panic and /raid, not /config: some of them are for the server owner only.
safety_settings = [
	ConfigMapping.SAFETY_ALERT_CHANNEL,
	ConfigMapping.PANIC_MAX_HOURS,
	ConfigMapping.ANTINUKE_ENABLED,
	ConfigMapping.ANTINUKE_LIMIT_CHANNEL_DELETE,
	ConfigMapping.ANTINUKE_LIMIT_ROLE_DELETE,
	ConfigMapping.ANTINUKE_LIMIT_KICK,
	ConfigMapping.ANTINUKE_LIMIT_BAN,
	ConfigMapping.ANTINUKE_LIMIT_WEBHOOK,
	ConfigMapping.ANTINUKE_LIMIT_PRUNE,
	ConfigMapping.ANTINUKE_LIMIT_GRANT,
	ConfigMapping.ANTINUKE_LIMIT_BOT_ADD,
	ConfigMapping.ANTINUKE_RESPONSE_CHANNEL_DELETE,
	ConfigMapping.ANTINUKE_RESPONSE_ROLE_DELETE,
	ConfigMapping.ANTINUKE_RESPONSE_KICK,
	ConfigMapping.ANTINUKE_RESPONSE_BAN,
	ConfigMapping.ANTINUKE_RESPONSE_WEBHOOK,
	ConfigMapping.ANTINUKE_RESPONSE_PRUNE,
	ConfigMapping.ANTINUKE_RESPONSE_GRANT,
	ConfigMapping.ANTINUKE_RESPONSE_BOT_ADD,
	ConfigMapping.RAID_ENABLED,
	ConfigMapping.RAID_JOINS,
	ConfigMapping.RAID_JOIN_SECONDS,
	ConfigMapping.RAID_MESSAGES,
	ConfigMapping.RAID_TIMEOUT_MINUTES,
	ConfigMapping.RAID_QUIET_MINUTES,
	ConfigMapping.RAID_PANIC,
	ConfigMapping.RAID_CHANNELS,
]

# Set with /staffmode, not /config: they are for the server owner only.
staffmode_settings = [
	ConfigMapping.STAFFMODE_ENABLED,
	ConfigMapping.STAFFMODE_CHANNEL,
	ConfigMapping.STAFFMODE_REQUESTERS,
	ConfigMapping.STAFFMODE_APPROVAL,
	ConfigMapping.STAFFMODE_APPROVERS,
	ConfigMapping.STAFFMODE_APPROVER_ROLE,
	ConfigMapping.STAFFMODE_WAITING_HOURS,
	ConfigMapping.STAFFMODE_CAP,
	ConfigMapping.STAFFMODE_CAP_MINUTES,
	ConfigMapping.STAFFMODE_MAX_MINUTES,
	ConfigMapping.STAFFMODE_PERMISSIONS,
	ConfigMapping.STAFFMODE_PROTECTED,
	ConfigMapping.STAFFMODE_STRICT,
]

# Set with /suggestion and /starboard, not /config.
engagement_settings = [
	ConfigMapping.SUGGESTION_FORUM,
	ConfigMapping.STARBOARD_CHANNEL,
	ConfigMapping.STARBOARD_THRESHOLD,
	ConfigMapping.STARBOARD_EMOJI,
]

# Set with /boost setup, not /config.
boost_settings = [
	ConfigMapping.BOOST_PERK_ROLES,
	ConfigMapping.BOOST_THANKS_CHANNEL,
	ConfigMapping.BOOST_THANKS_TEXT,
	ConfigMapping.BOOST_THANKS_EMBED,
	ConfigMapping.BOOST_ROLE_ANCHOR,
	ConfigMapping.BOOST_READY_ROLES,
	ConfigMapping.BOOST_OWN_ROLES,
]

# Set with /digest, not /config.
analytics_settings = [
	ConfigMapping.DIGEST_CHANNEL,
]

# Set with /network, not /config.
network_settings = [
	ConfigMapping.NETWORK_VERIFIED_ROLE,
	ConfigMapping.NETWORK_ANNOUNCE_CHANNEL,
]

# Set with /modmail setup and /ticket transcripts, not /config.
ticket_settings = [
	ConfigMapping.MODMAIL_ANONYMOUS,
	ConfigMapping.TRANSCRIPTS_ENABLED,
	ConfigMapping.TRANSCRIPT_CHANNEL,
	ConfigMapping.TRANSCRIPT_DAYS,
	ConfigMapping.TRANSCRIPT_DM,
]

docs = {
	# == tickets ==
	ConfigMapping.MODMAIL_ANONYMOUS  : "Toggle to send modmail replies as *Staff of* your server, without the name and role of whoever wrote them. Off by default. Set it with `/modmail setup`.",
	ConfigMapping.TRANSCRIPTS_ENABLED : "Toggle for making a transcript when a ticket closes. Off by default. Set it with `/ticket transcripts on` and `off`: someone with Manage Server has to accept the terms first, so changing only this setting does nothing. This isn't available yet.",
	ConfigMapping.TRANSCRIPT_CHANNEL : "Where the transcript of a closed ticket is posted. Pick a channel that only staff can see. Set it with `/ticket transcripts settings`. This isn't available yet.",
	ConfigMapping.TRANSCRIPT_DAYS    : "How many days I store the transcript of a closed ticket: from 30 up to 1825 (5 years). You pick it with `/ticket transcripts on`, and can change it with `/ticket transcripts settings`. With premium, staff can keep single tickets longer with `/ticket transcripts mark`. This isn't available yet.",
	ConfigMapping.TRANSCRIPT_DM      : "Toggle for sending members a copy of the transcript by DM when their ticket closes. On by default. Set it with `/ticket transcripts settings`. This isn't available yet.",

	# == automod ==
	ConfigMapping.AUTOMOD_LOG        : "The channel ID where general moderation actions and filter triggers are logged.",
	ConfigMapping.AUTOMOD_WARN_LOG   : "The channel ID specifically for logging user warnings and infraction thresholds.",

	# == cleanup ==
	ConfigMapping.CLEANUP_ENABLED    : "Toggle (True/False) to enable or disable the automatic message cleanup service.",
	ConfigMapping.CLEANUP_LOG        : "The channel ID where summaries of deleted messages and cleanup tasks are sent.",

	# == restore threads ==
	ConfigMapping.RESTORE_ARCHIVED   : "Toggle to automatically unarchive or 'bump' threads when they are closed by inactivity.",

	# == Log Changes ==
	ConfigMapping.LOG_CHANGES        : "Toggle for the log of changes to the bot's settings. If you never set it, the log is on once there is a default log channel (`/logging channel`).",
	ConfigMapping.CHANGE_LOG_CHANNEL : "The channel ID where the audit trail for config updates is maintained.",

	# === Threads ===
	ConfigMapping.PING_ON_THREAD: "Enables or disables an automatic notification to staff members whenever a new message is posted in a thread.",
	ConfigMapping.PING_ON_THREAD_ROLE: "Defines the specific staff role (ID or Name) that should be mentioned to ensure the team is alerted to thread activity.",
	ConfigMapping.PING_ON_THREAD_CHANNEL: "Specifies the dedicated channel where staff receive notifications about new thread activity. Enter a Channel ID to redirect pings away from public view and into a private staff-only logs or alerts channel.",

	# === Forum posts ===
	ConfigMapping.FORUM_HELPER_ROLE: "Members with this role can mark any forum post solved, as well as the post's author and staff.",
	ConfigMapping.FORUM_SLA_CHANNEL: "Premium: where staff are told about forum posts that wait too long for a staff reply. Set the hours per forum with `/forum sla`.",

	# === Ignored channels ===
	ConfigMapping.IGNORED_CHANNELS: f"Channels whose threads {BOT_NAME} fully ignores: no automod, reminders, thread pings, cleanup or archive recovery. Manage it with `/config ignore`.",

	# === Logging ===
	ConfigMapping.LOG_CHANNEL: "The default log channel: every kind of log without a channel of its own goes here. Set it with `/logging channel`.",
	ConfigMapping.LOG_MESSAGES_CHANNEL: "Where message logs go instead of the default log channel.",
	ConfigMapping.LOG_MEMBERS_CHANNEL: "Where member logs go instead of the default log channel.",
	ConfigMapping.LOG_SERVER_CHANNEL: "Where logs about the server itself (channels, permissions, roles, threads, emoji, webhooks, settings) go instead of the default log channel.",
	ConfigMapping.LOG_VOICE_CHANNEL: "Where voice logs go instead of the default log channel.",
	ConfigMapping.LOG_IGNORED_CHANNELS: "Channels, forums and categories that are left out of the logs. Manage it with `/logging ignore`.",
	ConfigMapping.LOG_IGNORED_ROLES: "Members with one of these roles are left out of the logs. Manage it with `/logging ignore`.",
	ConfigMapping.LOG_IGNORED_USERS: "Members who are left out of the logs. Manage it with `/logging ignore`.",
	ConfigMapping.LOG_IGNORED_BOTS: "Bots that are left out of the logs. Manage it with `/logging ignore`.",

	# === Cases ===
	ConfigMapping.CASE_REASON_REQUIRED: "Toggle: staff must give a reason with every warning, timeout and kick. Off by default. Set it with `/case require_reason`.",
	ConfigMapping.CASE_DM_WARN: "Toggle: members get a DM when they are warned. On by default. Set it with `/case message`.",
	ConfigMapping.CASE_DM_TIMEOUT: "Toggle: members get a DM when they are timed out. On by default. Set it with `/case message`.",
	ConfigMapping.CASE_DM_KICK: "Toggle: members get a DM when they are kicked. On by default. Set it with `/case message`.",
	ConfigMapping.CASE_DM_WARN_TEXT: "The text of the DM for a warning. Change it with `/case message`.",
	ConfigMapping.CASE_DM_TIMEOUT_TEXT: "The text of the DM for a timeout. Change it with `/case message`.",
	ConfigMapping.CASE_DM_KICK_TEXT: "The text of the DM for a kick. Change it with `/case message`.",

	# === Infraction points ===
	ConfigMapping.POINTS_WARN: "How many points a warning is worth: 0 to 100, 1 by default. Points count for 30 days. Set it with `/escalation points`.",
	ConfigMapping.POINTS_TIMEOUT: "How many points a timeout is worth: 0 to 100, 2 by default. Set it with `/escalation points`.",
	ConfigMapping.POINTS_KICK: "How many points a kick is worth: 0 to 100, 3 by default. Set it with `/escalation points`.",

	# === Server time zone ===
	ConfigMapping.TIMEZONE: "The server's time zone, such as `Europe/Amsterdam`, for everything that happens at a set time, such as `/schedule lock`. Summer time is handled for you. UTC if you never set it. Set it with `/config timezone`.",

	# === AFK ===
	ConfigMapping.AFK_NICKNAME: "Toggle to put `[AFK]` in front of a member's nickname while they are away with `/afk`. Off if you never set it. The bot needs Manage Nicknames, and can't rename the server owner or members with a role above its own.",

	# === Safety ===
	ConfigMapping.SAFETY_ALERT_CHANNEL: "Where staff get alerts from anti-nuke, raid detection and panic mode. The server owner also gets them by DM. Set it with `/safety alerts`.",
	ConfigMapping.PANIC_MAX_HOURS: "The most hours panic mode can last: 1 to 168. It then ends by itself. If you never set it, panic mode lasts until someone ends it. Set it with `/panic maximum`; only the server owner can.",
	ConfigMapping.NETWORK_ANNOUNCE_CHANNEL: "Premium: where announcements from the server network are posted in this server. Without it, this server gets none. Set it with `/network channel`.",
	ConfigMapping.ANTINUKE_ENABLED: "Whether anti-nuke steps in when a staff account or bot takes the server apart: `ENABLED` or `DISABLED` (default). Set it with `/antinuke switch`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_CHANNEL_DELETE: "How many deleted channels by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 3. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_ROLE_DELETE: "How many deleted roles by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 3. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_KICK: "How many kicked members by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 5. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_BAN: "How many banned members by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 5. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_WEBHOOK: "How many new webhooks by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 5. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_PRUNE: "How many prunes of inactive members by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 1. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_GRANT: "How many times that staff permissions are given to a role or member by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 1. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_LIMIT_BOT_ADD: "How many added bots by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 1. Set it with `/antinuke limit`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_CHANNEL_DELETE: "What anti-nuke does at the limit for deleted channels: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_ROLE_DELETE: "What anti-nuke does at the limit for deleted roles: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_KICK: "What anti-nuke does at the limit for kicked members: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_BAN: "What anti-nuke does at the limit for banned members: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_WEBHOOK: "What anti-nuke does at the limit for new webhooks: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_PRUNE: "What anti-nuke does at the limit for prunes of inactive members: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_GRANT: "What anti-nuke does at the limit for times that staff permissions are given to a role or member: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.ANTINUKE_RESPONSE_BOT_ADD: "What anti-nuke does at the limit for added bots: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.",
	ConfigMapping.RAID_ENABLED: "Whether raid detection steps in: `ENABLED` or `DISABLED` (default). Set it with `/raid switch`.",
	ConfigMapping.RAID_JOINS: "How many joins within the seconds below count as a raid: 1 to 500, or 0 to not watch joins. If you never set it, 10. Set it with `/raid settings`.",
	ConfigMapping.RAID_JOIN_SECONDS: "The seconds for the joins above: 5 to 600. If you never set it, 30. Set it with `/raid settings`.",
	ConfigMapping.RAID_MESSAGES: "How many messages in the whole server within 10 seconds count as a raid: 1 to 1000, or 0 to not watch them. If you never set it, 100. Set it with `/raid settings`.",
	ConfigMapping.RAID_TIMEOUT_MINUTES: "How many minutes a new member who writes something during a raid is timed out: 1 to 1440, or 0 for no timeout. If you never set it, 60. Set it with `/raid settings`.",
	ConfigMapping.RAID_QUIET_MINUTES: "After how many quiet minutes raid protection ends by itself: 1 to 1440. If you never set it, 10. Set it with `/raid settings`.",
	ConfigMapping.RAID_PANIC: "Whether a raid also switches panic mode on: `ENABLED` or `DISABLED` (default). Set it with `/raid settings`.",
	ConfigMapping.RAID_CHANNELS: "The channels that are locked during a raid. Set them with `/raid channel`.",
	# === Member standing ===
	ConfigMapping.STANDING_PILLAR_DAYS: "How many days a member has to be in the server for *Pillar of the community*: 365 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_PILLAR_CLEAN_DAYS: "How many days without a case *Pillar of the community* takes: 365 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_PILLAR_CREDITS: "How many solved-answer credits *Pillar of the community* takes: 25 by default, 0 for none. Set it with `/standing settings`.",
	ConfigMapping.STANDING_OUTSTANDING_DAYS: "How many days a member has to be in the server for *Outstanding*: 180 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_OUTSTANDING_CLEAN_DAYS: "How many days without a case *Outstanding* takes: 180 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_GOOD_DAYS: "How many days a member has to be in the server for *Good standing*: 30 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_GOOD_CLEAN_DAYS: "How many days without a case *Good standing* takes: 90 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_WATCH_POINTS: "From how many infraction points a member is on *Watch*: 1 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_WATCH_DAYS: "How many days a warning keeps a member on *Watch*: 30 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_CONCERN_DAYS: "How many days a timeout or kick keeps a member on *Concern*: 90 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_REPEAT_ESCALATIONS: "After how many automatic punishments from `/escalation` a member is a *Repeat offender*: 3 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_REPEAT_DAYS: "How many days those automatic punishments count: 90 by default. Set it with `/standing settings`.",
	ConfigMapping.STANDING_BANWATCH: "Toggle: member standing also asks Banwatch how many bans it knows for the member. Off by default. Set it with `/standing banwatch`. This isn't available yet.",
	# === Staff mode ===
	ConfigMapping.STAFFMODE_ENABLED: "Whether staff can ask for staff mode: `ENABLED` or `DISABLED` (default). Set it with `/staffmode setup` and `/staffmode switch`; only the server owner can.",
	ConfigMapping.STAFFMODE_CHANNEL: "Where requests for staff mode are posted, next to the DMs to everyone who can approve them. Use a channel only staff can see. Set it with `/staffmode channel`; only the server owner can.",
	ConfigMapping.STAFFMODE_REQUESTERS: "The staff roles that may ask for staff mode. Set them with `/staffmode requester`; only the server owner can.",
	ConfigMapping.STAFFMODE_APPROVAL: "Whether someone has to approve each request: `ENABLED` (default) or `DISABLED`. Set it with `/staffmode approval`; only the server owner can, and writing `DISABLED` here in another way has no effect.",
	ConfigMapping.STAFFMODE_APPROVERS: "The members who may approve staff mode, besides the server owner. Set them with `/staffmode approver`; only the server owner can. Someone who is added here in another way has to wait first, like someone who just got the approver role.",
	ConfigMapping.STAFFMODE_APPROVER_ROLE: "Members with this role may approve staff mode once they have had it for the waiting period. Set it with `/staffmode approverrole`; only the server owner can.",
	ConfigMapping.STAFFMODE_WAITING_HOURS: "How many hours someone has to have the approver role before they can approve: 24 (default) to 720. It can only go up. Set it with `/staffmode waiting`; only the server owner can.",
	ConfigMapping.STAFFMODE_CAP: "How many channels, roles and webhooks someone in staff mode can delete within the minutes below: 1 to 10. One more, and their staff mode ends and the channels come back. If you never set it, 2. It can't be switched off. Set it with `/staffmode cap`; only the server owner can.",
	ConfigMapping.STAFFMODE_CAP_MINUTES: "The minutes for the number above: 5 to 1440. If you never set it, 10. Set it with `/staffmode cap`; only the server owner can.",
	ConfigMapping.STAFFMODE_MAX_MINUTES: "The longest staff mode can last, extensions included: 15, 60 (default) or 240 minutes. Set it with `/staffmode maximum`; only the server owner can.",
	ConfigMapping.STAFFMODE_PERMISSIONS: "What the Staff mode role can do, as Discord's number for a set of permissions. Only channel permissions count, so it is never Administrator. If you never set it, Manage Channels. Set it with `/staffmode permissions`; only the server owner can.",
	ConfigMapping.STAFFMODE_PROTECTED: "Channels and categories that staff mode can't change or delete. Set them with `/staffmode protect`; only the server owner can.",
	ConfigMapping.STAFFMODE_STRICT: "Premium: strict mode, `ENABLED` or `DISABLED` (default). Staff mode then can't change or delete channels in Discord; `/staffmode delete` hides a channel, which is deleted 24 hours later unless someone undoes it. Set it with `/staffmode strict`; only the server owner can.",
	# === Automod rules ===
	ConfigMapping.AUTOMOD_RETENTION_DAYS: "How many days automod remembers who broke which rule: 30 to 730, 365 by default. It never stores what members wrote. What led to a case is kept as long as the case. Set it with `/automod retention`.",
	# === Engagement ===
	ConfigMapping.SUGGESTION_FORUM: "The forum where every new post is a suggestion that members vote on. Set it with `/suggestion setup`.",
	ConfigMapping.STARBOARD_CHANNEL: "The channel that messages with enough stars are copied to. Set it with `/starboard setup`.",
	ConfigMapping.STARBOARD_THRESHOLD: "How many stars a message needs for the starboard, 3 by default. The author's own star doesn't count. Set it with `/starboard setup`.",
	ConfigMapping.STARBOARD_EMOJI: "The reaction that counts as a star, ⭐ by default. Set it with `/starboard setup`.",
	# === Boosts ===
	ConfigMapping.BOOST_PERK_ROLES: "Extra roles for members while they boost the server. They lose them 3 days after their boost ends. Set it with `/boost setup`.",
	ConfigMapping.BOOST_THANKS_CHANNEL: "Where new boosters are thanked. Without a channel, nothing is posted. Set it with `/boost setup`.",
	ConfigMapping.BOOST_THANKS_TEXT: "The text that thanks a new booster. Change it with `/boost setup`.",
	ConfigMapping.BOOST_THANKS_EMBED: "The saved embed that thanks a new booster, instead of the text or below it. Pick it with `/boost setup`.",
	ConfigMapping.BOOST_ROLE_ANCHOR: "The role that boosters' own roles go just below. It's only used while `BOOST_OWN_ROLES` is on. Pick it with `/boost setup`.",
	ConfigMapping.BOOST_READY_ROLES: "Roles that members who boost can pick one of with `/boostrole choose`. They lose it 3 days after their boost ends. Set it with `/boost setup`.",
	ConfigMapping.BOOST_OWN_ROLES: "Whether members who boost can make a role of their own with `/boostrole set`. Off by default. Switch it with `/boost setup`.",
	# === Analytics ===
	ConfigMapping.DIGEST_CHANNEL: "Where the weekly digest is posted, every Monday at 09:00 in the server's time zone (`/config timezone`). Use a channel only staff can see. Set it with `/digest channel`.",
	# === Server networks ===
	ConfigMapping.NETWORK_VERIFIED_ROLE: "Premium: the role that members need before they get roles from the server network. Pick the one that your verification bot gives. If it is deleted, nobody gets synced roles until you pick another one. Set it with `/network verified`; only the server owner can.",
}
