---
layout: default
title: Utility
parent: Guides
nav_order: 11
---

# Utility: sticky messages, locks and look-ups

![/userinfo, a sticky message that moves down, and a channel that is locked and opened](../videos/utility.gif)

*`/userinfo`, a sticky message that stays at the bottom, and `/lock` and `/unlock`.*

## Keep a message at the bottom

Run `/sticky set` in the channel and fill in the text. When someone posts, the bot moves the message down again, at most once every 15
seconds. `/sticky remove` takes it away.

## Lock a channel

- `/lock` makes a channel read-only, and `/unlock` puts its permissions back exactly as they were.
- With `duration`, it opens by itself.
- `/schedule lock add` locks a channel at set hours, such as every night. Set your time zone first, with `/config timezone`.
- For the whole server at once, use [panic mode](safety.md).

## For everyone

- `/afk` tells whoever mentions you that you're away. Your next message ends it.
- `/userinfo`, `/avatar`, `/roleinfo` and `/serverinfo` look things up. Only you see the answer.

Commands: [/sticky](../commands/Sticky.md), [/lock, /unlock and /schedule](../commands/Lock.md), [/afk](../commands/Afk.md),
[/userinfo, /serverinfo, /avatar and /roleinfo](../commands/Info.md)
