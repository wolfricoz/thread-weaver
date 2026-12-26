---
layout: default
title: Moderation
parent: Guides
nav_order: 4
---

# Moderation: cases and clean-up

![A member's history, the escalation steps, and /purge with its preview](../videos/moderation.gif)

*A member's history, the automatic steps, and `/purge`, which shows what it will delete first.*

## Handle a member

1. **Warn, time out or kick** with `/warn`, `/timeout` and `/kick`. Each one is a case with a number, goes to the moderation log,
   and the member gets a DM.
2. **Look someone up** with `/history`, and one case with `/case view`.
3. **Write something down** with `/note`. The member isn't told.

## Let points do the work

A warning is 1 point, a timeout 2 and a kick 3. They count for 30 days. With `/escalation add` you choose what happens at how many
points, for example a timeout of `1h` at 3 points, `1d` at 6, and a kick at 9.

## Delete many messages

`/purge` deletes up to 1,000 messages. You can filter on a member, a text, links, age and more. You see how many messages it is about,
with examples, and nothing is deleted until you confirm.

## Good to know

- `/case require_reason` makes staff give a reason every time.
- `/case message` changes the DM that members get, or switches it off.
- With `/staff group` the server owner decides which roles are staff and what they may do.

Commands: [/warn, /timeout, /kick, /note, /history, /case, /escalation](../commands/Moderation.md), [/purge](../commands/Purge.md),
[/staff](../commands/Staff.md), [/standing](../commands/Standing.md)
