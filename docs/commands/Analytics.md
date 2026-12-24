---
layout: default
title: Analytics
parent: Commands
nav_order: 2
---

<h1>Analytics</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Get the server's numbers every week, next to the week before.


### `channel`

**Usage:** `/digest channel <channel>`

> Every Monday at 09:00, the bot posts last week's numbers next to the week before: members who joined and left, messages, and what the modules you use did (forum posts, tickets, cases, automod, boosts). The time is the server's own, set with `/config timezone`; without one it's UTC. The first digest comes next Monday. Leave `channel` empty to stop it.

Pick a channel only staff can see: the bot warns you if everyone can. The digest has totals only and never names a member. Bots don't count, and neither do messages that automod removed. A week is seven whole days in UTC, up to the day before the digest.

If the channel is deleted, the digest stops and the bot tells you once.

**Permissions:**
- Manage Server, or a staff group that can set up the weekly digest
- Me: View Channel and Send Messages in the channel

---

### `preview`

**Usage:** `/digest preview`

> Shows the numbers of the week that is still going, with the totals of the whole week before, and when the next digest comes. Only you see it. It works without a digest channel too.

**Permissions:**
- Manage Server, or a staff group that can set up the weekly digest

---

