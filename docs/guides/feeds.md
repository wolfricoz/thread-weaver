---
layout: default
title: Feeds
parent: Guides
nav_order: 14
---

# Feeds: post news by itself

![The list of feeds, and a test that posts the newest item](../videos/feeds.gif)

*The list of feeds, and `/feed test`, which posts the newest item.*

## Follow a website

1. **Run `/feed add`.** Pick the source, give the link, and choose the channel.
2. **Pick a role to ping**, if you want one. It's the only thing a feed can ping.
3. **Check how it looks** with `/feed test`. It posts the newest item without pinging.

After that, everything new is posted by itself. What was already there isn't.

## What you can follow

- **RSS / Atom:** the address of the feed, or of a website that has one.
- **Bluesky:** a profile's new posts, without replies and reposts.
- **Twitch** and **YouTube:** only if whoever runs the bot has switched them on.

## Good to know

- `message` adds a text above each item, with [placeholders](../placeholders.md) such as `{title}`.
- To stop for a while, use `/feed edit` with `paused: True`.
- If a feed can't be read 10 times in a row, the bot pauses it and tells you.
- Free servers can have 5 feeds, checked every 15 minutes. See [Premium](../premium.md) for more.

Commands: [/feed](../commands/Feeds.md)
