---
layout: default
title: Web Dashboard
nav_order: 4
---

# Web Dashboard

What you set up with commands, you can also set up on the **web dashboard**, where you see everything of a module at once.

**[Open the dashboard →](https://strykerdevelopment.com)**

---

## Getting in

1. Go to the [dashboard](https://strykerdevelopment.com).
2. Sign in with your Discord account.
3. Pick your server. You only see servers that you own or where you have **Administrator**.

`/setup` and `/help` in Discord have a button to the dashboard too.

## Who may change what

Once you're in, the rules are the same as for the commands:

- Most settings need **Manage Server**, or the staff permission that the command needs. See `/staff group`.
- Only the **server owner** can change staff groups, safety alerts, anti-nuke and its trusted list,
  staff mode, and the network a server is in.
- Roles for members to pick, or for boosters, must be ones that you could hand out yourself.

If the bot refuses something, you see the same reason as in Discord. Changes are posted in the log of setting changes, with
your name, if your server has one.

## Guided setup

Guided setup is the same as `/setup`:

1. **Pick a preset, or modules one by one.** What isn't picked stays as it is.

   | Preset              | Modules                              |
   |---------------------|--------------------------------------|
   | **Forum community** | Forums, Automod, Logging             |
   | **Safety**          | Moderation, Automod, Safety, Logging |
   | **Everything**      | All of them                          |

2. **See what your choice does.** If a module was set up before, such as automod rules from an earlier try, you are told
   what goes on as soon as it's switched on.
3. **Answer what each module needs**, such as a channel for the logs. You can leave anything empty and do it later.
4. **Set your time zone**, for the weekly digest and scheduled locks.
5. **Read the permission check**: what the bot still needs, and how to fix it.

Anti-nuke, raid detection and automod rules stay off until you choose them, and you see what they do first. Setup makes no
channels or roles, so make a channel that only staff can see before you start. If you set up tickets or counting, the bot posts
a message in the channel you pick.

## What you can set up

| Module         | On the dashboard                                                                                    |
|----------------|-----------------------------------------------------------------------------------------------------|
| **Every server** | Modules on or off, time zone, ignored channels, saved embeds                                    |
| **Forums**     | Your forums, solved posts, quiet posts, tag rules, post forms, blocked words, patterns and clean-up  |
| **Moderation** | Staff groups, points and automatic punishments                                                       |
| **Automod**    | Rules, and the roles and channels they skip                                                          |
| **Safety**     | Alerts, anti-nuke and its trusted list, raid detection, staff mode                                   |
| **Logging**    | The channel for each kind of log, and what is left out                                               |
| **Roles**      | Role panels                                                                                          |
| **Automation** | Autoresponders and tags                                                                              |
| **Tickets**    | Panels, ticket types and modmail                                                                     |
| **Engagement** | Counting, suggestions and the starboard                                                              |
| **Boosts**     | Extra roles, the thank-you message, and boosters' own roles                                          |
| **Feeds**      | Websites, Bluesky and Twitch                                                                         |
| **Utility**    | Sticky messages and scheduled locks                                                                  |
| **Analytics**  | The channel for the weekly digest                                                                    |
| **Networks**   | Linking your servers, role pairs, the verified role and the announcement channel                     |

## What stays in Discord

- **Members' data.** Tickets, cases, automod hits and who boosts aren't on the dashboard.
- **Actions**, such as `/warn`, `/purge`, `/lock` and `/panic on`.
- **Channel permissions** and restoring deleted channels: `/permissions` and `/snapshot`.

## Permission check

The dashboard shows the same check as `/config permissioncheck`: what the bot misses for the modules that are on, which roles
it can't give, and which channels or roles were deleted. Problems in channels that you can't see are only counted.

---

Related reading: [Commands](commands.md) · [Configuration](config.md) · [Changelog](changelog.md)
