---
layout: default
title: Logging
parent: Guides
nav_order: 6
---

# Logging: see what happens

![Edits, deleted messages and changed settings show up in the log channels](../videos/logging.gif)

*Edits, deleted messages and changed settings in the log channels.*

## Start logging

1. **Make a channel** that only staff can see.
2. **Run `/logging channel`** with the kind `default` and that channel. One channel is enough: every kind of log without a channel of its
   own goes there.
3. **Give the bot View Audit Log.** It needs that for kicks, bans, and changes to channels, roles and the server.

## Make it quieter

- Give a busy kind of log its own channel, with `/logging channel` again.
- `/logging ignore` leaves out a channel, a category, a role, a member or a bot.

## Good to know

- Leave both options of `/logging channel` empty to see where every log goes now.
- If not everyone who can read the log can see a channel, the log doesn't show that channel's name or what happened in it.
- Changes to the bot's settings are always logged, also for members and channels you leave out.

Commands: [/logging](../commands/Logging.md)
