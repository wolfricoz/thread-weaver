---
layout: default
title: Configuration

nav_order: 2
---

<h1>Configuration</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>





<h2>Channels</h2>

### AUTOMOD_LOG
The channel ID where general moderation actions and filter triggers are logged.

### AUTOMOD_WARN_LOG
The channel ID specifically for logging user warnings and infraction thresholds.

### CLEANUP_LOG
The channel ID where summaries of deleted messages and cleanup tasks are sent.

### CHANGES_LOG
The channel ID where the audit trail for config updates is maintained.

### PING_ON_THREAD_CHANNEL
Specifies the dedicated channel where staff receive notifications about new thread activity. Enter a Channel ID to redirect pings away from public view and into a private staff-only logs or alerts channel.

### FORUM_SLA_CHANNEL
Premium: where staff are told about forum posts that wait too long for a staff reply. Set the hours per forum with `/forum sla`.
<h2>Roles</h2>

### PING_ON_THREAD_ROLE
Defines the specific staff role (ID or Name) that should be mentioned to ensure the team is alerted to thread activity.

### FORUM_HELPER_ROLE
Members with this role can mark any forum post solved, as well as the post's author and staff.
<h2>Toggles</h2>

### CLEANUP_ENABLED
Toggle (True/False) to enable or disable the automatic message cleanup service.

### RESTORE_ARCHIVED
Toggle to automatically unarchive or 'bump' threads when they are closed by inactivity.

### LOG_CONFIG_CHANGES
Toggle for the log of changes to the bot's settings. If you never set it, the log is on once there is a default log channel (`/logging channel`).

### PING_ON_THREAD
Enables or disables an automatic notification to staff members whenever a new message is posted in a thread.

### AFK_NICKNAME
Toggle to put `[AFK]` in front of a member's nickname while they are away with `/afk`. Off if you never set it. The bot needs Manage Nicknames, and can't rename the server owner or members with a role above its own.
<h2>Channel lists</h2>

### IGNORED_CHANNELS
Channels whose threads Forum Manager fully ignores: no automod, reminders, thread pings, cleanup or archive recovery. Manage it with `/config ignore`.
<h2>Server</h2>

### TIMEZONE
The server's time zone, such as `Europe/Amsterdam`, for everything that happens at a set time, such as `/schedule lock`. Summer time is handled for you. UTC if you never set it. Set it with `/config timezone`.
<h2>Logging</h2>

### LOG_CHANNEL
The default log channel: every kind of log without a channel of its own goes here. Set it with `/logging channel`.

### LOG_MESSAGES_CHANNEL
Where message logs go instead of the default log channel.

### LOG_MEMBERS_CHANNEL
Where member logs go instead of the default log channel.

### LOG_SERVER_CHANNEL
Where logs about the server itself (channels, permissions, roles, threads, emoji, webhooks, settings) go instead of the default log channel.

### LOG_VOICE_CHANNEL
Where voice logs go instead of the default log channel.

### LOG_IGNORED_CHANNELS
Channels, forums and categories that are left out of the logs. Manage it with `/logging ignore`.

### LOG_IGNORED_ROLES
Members with one of these roles are left out of the logs. Manage it with `/logging ignore`.

### LOG_IGNORED_USERS
Members who are left out of the logs. Manage it with `/logging ignore`.

### LOG_IGNORED_BOTS
Bots that are left out of the logs. Manage it with `/logging ignore`.
<h2>Engagement</h2>

### SUGGESTION_FORUM
The forum where every new post is a suggestion that members vote on. Set it with `/suggestion setup`.

### STARBOARD_CHANNEL
The channel that messages with enough stars are copied to. Set it with `/starboard setup`.

### STARBOARD_THRESHOLD
How many stars a message needs for the starboard, 3 by default. The author's own star doesn't count. Set it with `/starboard setup`.

### STARBOARD_EMOJI
The reaction that counts as a star, ⭐ by default. Set it with `/starboard setup`.
<h2>Moderation</h2>

### CASE_REASON_REQUIRED
Toggle: staff must give a reason with every warning, timeout and kick. Off by default. Set it with `/case require_reason`.

### CASE_DM_WARN
Toggle: members get a DM when they are warned. On by default. Set it with `/case message`.

### CASE_DM_TIMEOUT
Toggle: members get a DM when they are timed out. On by default. Set it with `/case message`.

### CASE_DM_KICK
Toggle: members get a DM when they are kicked. On by default. Set it with `/case message`.

### CASE_DM_WARN_TEXT
The text of the DM for a warning. Change it with `/case message`.

### CASE_DM_TIMEOUT_TEXT
The text of the DM for a timeout. Change it with `/case message`.

### CASE_DM_KICK_TEXT
The text of the DM for a kick. Change it with `/case message`.

### POINTS_WARN
How many points a warning is worth: 0 to 100, 1 by default. Points count for 30 days. Set it with `/escalation points`.

### POINTS_TIMEOUT
How many points a timeout is worth: 0 to 100, 2 by default. Set it with `/escalation points`.

### POINTS_KICK
How many points a kick is worth: 0 to 100, 3 by default. Set it with `/escalation points`.

### STANDING_PILLAR_DAYS
How many days a member has to be in the server for *Pillar of the community*: 365 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_PILLAR_CLEAN_DAYS
How many days without a case *Pillar of the community* takes: 365 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_PILLAR_CREDITS
How many solved-answer credits *Pillar of the community* takes: 25 by default, 0 for none. Set it with `/standing settings`. This isn't available yet.

### STANDING_OUTSTANDING_DAYS
How many days a member has to be in the server for *Outstanding*: 180 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_OUTSTANDING_CLEAN_DAYS
How many days without a case *Outstanding* takes: 180 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_GOOD_DAYS
How many days a member has to be in the server for *Good standing*: 30 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_GOOD_CLEAN_DAYS
How many days without a case *Good standing* takes: 90 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_WATCH_POINTS
From how many infraction points a member is on *Watch*: 1 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_WATCH_DAYS
How many days a warning keeps a member on *Watch*: 30 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_CONCERN_DAYS
How many days a timeout or kick keeps a member on *Concern*: 90 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_REPEAT_ESCALATIONS
After how many automatic punishments from `/escalation` a member is a *Repeat offender*: 3 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_REPEAT_DAYS
How many days those automatic punishments count: 90 by default. Set it with `/standing settings`. This isn't available yet.

### STANDING_BANWATCH
Toggle: member standing also asks Banwatch how many bans it knows for the member. Off by default. Set it with `/standing banwatch`. This isn't available yet.

### AUTOMOD_RETENTION_DAYS
How many days automod remembers who broke which rule: 30 to 730, 365 by default. It never stores what members wrote. What led to a case is kept as long as the case. Set it with `/automod retention`.
<h2>Boosts</h2>

### BOOST_PERK_ROLES
Extra roles for members while they boost the server. They lose them 3 days after their boost ends. Set it with `/boost setup`.

### BOOST_THANKS_CHANNEL
Where new boosters are thanked. Without a channel, nothing is posted. Set it with `/boost setup`.

### BOOST_THANKS_TEXT
The text that thanks a new booster. Change it with `/boost setup`.

### BOOST_THANKS_EMBED
The saved embed that thanks a new booster, instead of the text or below it. Pick it with `/boost setup`.

### BOOST_ROLE_ANCHOR
Members who boost can make a role of their own with `/boostrole set`, and it goes just below this role. Without this role, they can't. Pick it with `/boost setup`.
<h2>Analytics</h2>

### DIGEST_CHANNEL
Where the weekly digest is posted, every Monday at 09:00 in the server's time zone (`/config timezone`). Use a channel only staff can see. Set it with `/digest channel`.
<h2>Tickets</h2>

### MODMAIL_ANONYMOUS
Toggle to send modmail replies as *Staff of* your server, without the name and role of whoever wrote them. Off by default. Set it with `/modmail setup`.

### TRANSCRIPTS_ENABLED
Toggle for making a transcript when a ticket closes. Off by default. Set it with `/ticket transcripts on` and `off`: someone with Manage Server has to accept the terms first, so changing only this setting does nothing. This isn't available yet.

### TRANSCRIPT_CHANNEL
Where the transcript of a closed ticket is posted. Pick a channel that only staff can see. Set it with `/ticket transcripts settings`. This isn't available yet.

### TRANSCRIPT_DAYS
How many days I store the transcript of a closed ticket: from 30 up to 1825 (5 years). You pick it with `/ticket transcripts on`, and can change it with `/ticket transcripts settings`. With premium, staff can keep single tickets longer with `/ticket transcripts mark`. This isn't available yet.

### TRANSCRIPT_DM
Toggle for sending members a copy of the transcript by DM when their ticket closes. On by default. Set it with `/ticket transcripts settings`. This isn't available yet.
<h2>Server networks</h2>

### NETWORK_VERIFIED_ROLE
Premium: the role that members need before they get roles from the server network. Pick the one that your verification bot gives. If it is deleted, nobody gets synced roles until you pick another one. Set it with `/network verified`; only the server owner can.

### NETWORK_ANNOUNCE_CHANNEL
Premium: where announcements from the server network are posted in this server. Without it, this server gets none. Set it with `/network channel`.
<h2>Safety</h2>

### SAFETY_ALERT_CHANNEL
Where staff get alerts from anti-nuke, raid detection and panic mode. The server owner also gets them by DM. Set it with `/safety alerts`.

### PANIC_MAX_HOURS
The most hours panic mode can last: 1 to 168. It then ends by itself. If you never set it, panic mode lasts until someone ends it. Set it with `/panic maximum`; only the server owner can.

### ANTINUKE_ENABLED
Whether anti-nuke steps in when a staff account or bot takes the server apart: `ENABLED` or `DISABLED` (default). Set it with `/antinuke switch`; only the server owner can.

### ANTINUKE_LIMIT_CHANNEL_DELETE
How many deleted channels by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 3. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_ROLE_DELETE
How many deleted roles by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 3. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_KICK
How many kicked members by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 5. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_BAN
How many banned members by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 5. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_WEBHOOK
How many new webhooks by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 5. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_PRUNE
How many prunes of inactive members by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 1. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_GRANT
How many times that staff permissions are given to a role or member by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 1. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_LIMIT_BOT_ADD
How many added bots by one person within 10 minutes make anti-nuke step in: 1 to 100, or 0 to not watch it. If you never set it, 1. Set it with `/antinuke limit`; only the server owner can.

### ANTINUKE_RESPONSE_CHANNEL_DELETE
What anti-nuke does at the limit for deleted channels: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_ROLE_DELETE
What anti-nuke does at the limit for deleted roles: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_KICK
What anti-nuke does at the limit for kicked members: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_BAN
What anti-nuke does at the limit for banned members: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_WEBHOOK
What anti-nuke does at the limit for new webhooks: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_PRUNE
What anti-nuke does at the limit for prunes of inactive members: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_GRANT
What anti-nuke does at the limit for times that staff permissions are given to a role or member: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### ANTINUKE_RESPONSE_BOT_ADD
What anti-nuke does at the limit for added bots: `ALERT` (only tell), `STRIP` (take their roles, the default), `KICK` (take their roles and kick them) or `PANIC` (take their roles and switch panic mode on). Set it with `/antinuke response`; only the server owner can.

### RAID_ENABLED
Whether raid detection steps in: `ENABLED` or `DISABLED` (default). Set it with `/raid switch`.

### RAID_JOINS
How many joins within the seconds below count as a raid: 1 to 500, or 0 to not watch joins. If you never set it, 10. Set it with `/raid settings`.

### RAID_JOIN_SECONDS
The seconds for the joins above: 5 to 600. If you never set it, 30. Set it with `/raid settings`.

### RAID_MESSAGES
How many messages in the whole server within 10 seconds count as a raid: 1 to 1000, or 0 to not watch them. If you never set it, 100. Set it with `/raid settings`.

### RAID_TIMEOUT_MINUTES
How many minutes a new member who writes something during a raid is timed out: 1 to 1440, or 0 for no timeout. If you never set it, 60. Set it with `/raid settings`.

### RAID_QUIET_MINUTES
After how many quiet minutes raid protection ends by itself: 1 to 1440. If you never set it, 10. Set it with `/raid settings`.

### RAID_PANIC
Whether a raid also switches panic mode on: `ENABLED` or `DISABLED` (default). Set it with `/raid settings`.

### RAID_CHANNELS
The channels that are locked during a raid. Set them with `/raid channel`.
<h2>Staff mode</h2>

### STAFFMODE_ENABLED
Whether staff can ask for staff mode: `ENABLED` or `DISABLED` (default). Set it with `/staffmode setup` and `/staffmode switch`; only the server owner can.

### STAFFMODE_CHANNEL
Where requests for staff mode are posted, next to the DMs to everyone who can approve them. Use a channel only staff can see. Set it with `/staffmode channel`; only the server owner can.

### STAFFMODE_REQUESTERS
The staff roles that may ask for staff mode. Set them with `/staffmode requester`; only the server owner can.

### STAFFMODE_APPROVAL
Whether someone has to approve each request: `ENABLED` (default) or `DISABLED`. Set it with `/staffmode approval`; only the server owner can, and writing `DISABLED` here in another way has no effect.

### STAFFMODE_APPROVERS
The members who may approve staff mode, besides the server owner. Set them with `/staffmode approver`; only the server owner can. Someone who is added here in another way has to wait first, like someone who just got the approver role.

### STAFFMODE_APPROVER_ROLE
Members with this role may approve staff mode once they have had it for the waiting period. Set it with `/staffmode approverrole`; only the server owner can.

### STAFFMODE_WAITING_HOURS
How many hours someone has to have the approver role before they can approve: 24 (default) to 720. It can only go up. Set it with `/staffmode waiting`; only the server owner can.

### STAFFMODE_CAP
How many channels, roles and webhooks someone in staff mode can delete within the minutes below: 1 to 10. One more, and their staff mode ends and the channels come back. If you never set it, 2. It can't be switched off. Set it with `/staffmode cap`; only the server owner can.

### STAFFMODE_CAP_MINUTES
The minutes for the number above: 5 to 1440. If you never set it, 10. Set it with `/staffmode cap`; only the server owner can.

### STAFFMODE_MAX_MINUTES
The longest staff mode can last, extensions included: 15, 60 (default) or 240 minutes. Set it with `/staffmode maximum`; only the server owner can.

### STAFFMODE_PERMISSIONS
What the Staff mode role can do, as Discord's number for a set of permissions. Only channel permissions count, so it is never Administrator. If you never set it, Manage Channels. Set it with `/staffmode permissions`; only the server owner can.

### STAFFMODE_PROTECTED
Channels and categories that staff mode can't change or delete. Set them with `/staffmode protect`; only the server owner can.

### STAFFMODE_STRICT
Premium: strict mode, `ENABLED` or `DISABLED` (default). Staff mode then can't change or delete channels in Discord; `/staffmode delete` hides a channel, which is deleted 24 hours later unless someone undoes it. Set it with `/staffmode strict`; only the server owner can.