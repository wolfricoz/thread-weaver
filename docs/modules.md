---
layout: default
title: All modules
nav_order: 2
---

# All modules

Everything Community Weaver does belongs to a module. You choose per server which ones are on:

- `/setup` switches on what you pick, and asks what each module needs. You can run it again at any time.
- `/modules list` shows them, and which are on.
- `/modules switch` switches a single one on or off. You need Manage Server. A module that is off keeps its settings.
- `/config permissioncheck` shows what the bot still needs for the modules you use.

Every module has a [guide](guides.md) with a video.

You can do the same on the [web dashboard](dashboard.md). Some things have a limit on free servers, or need premium: see
[Premium](premium.md).

## Core

Always on: guided setup, the settings, help, saved embeds, your data, and the module switch itself. Exports are always there too, but
need premium.

Guide: [Core](guides/core.md)

Commands: [/setup](commands/Setup.md), [/config](commands/Config.md), [/modules](commands/Modules.md), [/help and /privacy](commands/General.md),
[/embed](commands/Embeds.md), [/gdpr](commands/Gdpr.md), [/export](commands/Export.md), [/support](commands/Support.md)

## Forums

For forums where people ask questions or give feedback:

- Buttons on every new post, to mark it solved, close it, rename it or hand it over.
- Credit for whoever solved a post, and similar posts under a new one.
- Forms for new posts, rules for tags, and a question to the author when a post goes quiet.
- Keep-alive, so threads you choose aren't archived.
- Clean-up of old, quiet or abandoned posts, and alerts about posts that wait for staff.
- Checks per forum on length, words, patterns and duplicate posts. These need the Automod module as well.

Guide: [Forums](guides/forums.md)

Commands: [/forum](commands/Forums.md), [/post](commands/Posts.md), [/solved and /reopen](commands/Solved.md),
[/keepalive](commands/KeepAlive.md), [/cleanup](commands/CleanUp.md), [/promote](commands/Promotion.md)

## Automod

Rules that check every new and edited message: words, invites, links, phishing links, mentions, floods, repeats,
capitals, emoji, file types, invisible text, spam bots, and channels for only media or only text. A rule can log, delete,
warn, time out or kick, and can skip roles and channels.

Guide: [Automod](guides/automod.md)

Commands: [/automod](commands/AutoMod.md)

## Moderation

Staff groups with their own permissions in the bot, and numbered cases for warnings, timeouts, kicks and notes. Points
can lead to an automatic timeout or kick. Member standing shows staff at a glance how someone is doing. `/purge` deletes many messages at once.

Guide: [Moderation](guides/moderation.md)

Commands: [/warn, /timeout, /kick, /note, /history, /case, /escalation](commands/Moderation.md),
[/staff](commands/Staff.md), [/standing](commands/Standing.md), [/purge](commands/Purge.md)

## Safety

- Anti-nuke stops a staff account or bot that takes the server apart.
- Raid detection locks the channels you picked when many members join or post at once.
- Panic mode makes every channel read-only until you end it.
- Daily backups of your channels, to bring back deleted ones. Messages can't come back.
- Channel permissions: copy them, use templates, and undo a change for up to 7 days.
- Staff mode: staff get the right to manage channels only when they need it, for a limited time, after someone approves it.

Guide: [Safety](guides/safety.md)

Commands: [/safety, /antinuke, /raid, /panic, /snapshot](commands/Safety.md), [/permissions](commands/Permissions.md),
[/staffmode](commands/StaffMode.md)

## Logging

Posts what happens on the server to your log channels: messages, members, moderation, the server itself, voice, and
changes to the bot's settings. Each kind can have its own channel, and you can leave channels, roles, members and bots out.

Guide: [Logging](guides/logging.md)

Commands: [/logging](commands/Logging.md)

## Tickets

Members open a ticket with a button: a private thread with your staff, or a post in a forum. With modmail, members reach
your staff by sending the bot a DM.

Guide: [Tickets](guides/tickets.md)

Commands: [/ticket](commands/Tickets.md), [/modmail and /reply](commands/Modmail.md)

## Automation

Autoresponders answer messages that match a text or regex. Tags are saved answers that members post with `/tag`.

Guide: [Automation](guides/automation.md)

Commands: [/autoresponder](commands/Autoresponders.md), [/tags and /tag](commands/Tags.md)

## Roles

Panels where members pick their own roles with buttons or a dropdown.

Guide: [Roles](guides/roles.md)

Commands: [/rolepanel](commands/RolePanels.md)

## Engagement

Counting channels, suggestions that members vote on, and a starboard.

Guide: [Engagement](guides/engagement.md)

Commands: [/counting](commands/Counting.md), [/suggestion](commands/Suggestions.md), [/starboard](commands/Starboard.md)

## Utility

Sticky messages, channel locks (also at set hours), `/afk`, and details about members, roles and the server.

Guide: [Utility](guides/utility.md)

Commands: [/sticky](commands/Sticky.md), [/lock, /unlock and /schedule](commands/Lock.md), [/afk](commands/Afk.md),
[/userinfo, /serverinfo, /avatar and /roleinfo](commands/Info.md)

## Boosts

Extra roles and a thank-you for members who boost, and a list of roles they can pick one from. You can also let them make
a role of their own; that is off by default.

Guide: [Boosts](guides/boosts.md)

Commands: [/boost](commands/Boosts.md), [/boostrole](commands/BoostRole.md)

## Analytics

A weekly digest with the server's numbers, for staff. Totals only, never names.

Guide: [Analytics](guides/analytics.md)

Commands: [/digest](commands/Analytics.md)

## Feeds

Posts what's new on websites with an RSS or Atom feed, on Bluesky and on Twitch. Twitch only works if whoever runs the bot
has set it up.

Guide: [Feeds](guides/feeds.md)

Commands: [/feed](commands/Feeds.md)

## Networks

Links servers with the same owner, up to 25. Members can get matching roles in each of them, and you can post an
announcement in all of them at once. Needs premium for the home server only.

Guide: [Networks](guides/networks.md)

Commands: [/network](commands/Network.md)
