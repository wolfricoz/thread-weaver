---
layout: default
title: Premium
nav_order: 8
---

# Premium

Premium belongs to a server, not to a person: everyone on a premium server can use it.

You can buy it on the [dashboard](https://strykerdevelopment.com), or in the bot's Discord store when the bot shows a buy
button under the answer to a premium command. Both ways give the same premium, in all our bots. Whoever bought it in
Discord manages it there, under **User Settings > Subscriptions**.

Safety is free, and so is the core of every module. Premium takes away limits, and adds tools that save staff time.

## Limits

| What | Free | Premium |
|------|------|---------|
| Threads kept open (`/keepalive`) | 25 | No limit of ours |
| Blocked words per forum (`/forum blacklist_word`) | 15 | No limit |
| Autoresponders (`/autoresponder`) | 25 | No limit |
| Sticky messages (`/sticky`) | 3 | No limit |
| Scheduled locks (`/schedule lock`) | 3 | No limit |
| Feeds (`/feed`) | 5 | 50 |
| How often feeds are checked | Every 15 minutes | Every 5 minutes |

Discord has a limit of its own of 1,000 open threads per server. The bot stops at 950.

## Only with premium

**Forums**

- `/forum patterns`: regexes that block a post, warn staff about it, or have to be in it.
- `/forum duplicates`: stop members from making the same post again.
- `/forum sla`: tell staff when a post waits too long for a staff reply, with a daily list.
- `/promote`: show a post in another channel or forum.
- `/cleanup abandoned`, `/cleanup old`, `/cleanup inactivity`, `/cleanup regex` and `/cleanup missing_starter`: automatic
  clean-up.
- `/forum purge` with `archive` on: save each post in your moderation log channel before it is deleted.

**Exports**

- `/export thread`, `/export threads`, `/export forum`, `/export channel` and `/export category`: a copy to keep.

**Channels**

- `/permissions set`: change permissions on many channels at once.
- Link buttons on sticky messages.

**Server networks**

Only the home server needs premium; it covers every server in the network.

- `/network create`: link the servers you own, and let a role in one give a role in another.
- `/network announce`: post an announcement in all of them at once.

**Staff mode**

- Strict mode (`/staffmode strict`): staff delete channels through the bot, and a deletion can be undone for 24 hours.

## When premium ends

Nothing is deleted.

- **Autoresponders, sticky messages, scheduled locks and feeds:** the oldest ones go on, up to the free limit. The others
  wait, and go on when premium is back. Link buttons are left off sticky messages.
- **Kept threads:** while 25 or more are open, the bot doesn't open archived ones again.
- **Blocked words:** they all keep working, but you can't add any while you have 15 or more.
- **Regexes, duplicate posts and reply times:** they stop.
- **Networks:** roles and announcements pause until premium is back. Members keep the roles they have.
- **Strict mode:** it stops, and staff mode goes on without it.
- **Clean-up:** what you set up keeps running. Switch `CLEANUP_ENABLED` off with `/config toggles` to stop all of it.
