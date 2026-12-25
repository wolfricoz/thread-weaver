---
layout: default
title: Standing
parent: Commands
nav_order: 32
---

<h1>Standing</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Set up member standing: how staff see at a glance how a member is doing.


### `settings`

**Usage:** `/standing settings <pillar_days> <pillar_clean> <pillar_credits> <outstanding_days> <outstanding_clean> <good_days> <good_clean> <watch_points> <watch_days> <concern_days> <repeat_escalations> <repeat_days> <reset>`

> This isn't available yet.

Member standing tells staff at a glance how a member is doing: one of seven levels, with everything it's based on.
Staff who can see cases find it in `/userinfo`, `/history` and `/case view`, and behind the **Standing** button on a
ticket. It never does anything by itself, nothing is stored, and members only see their own with `/gdpr data`.

Use the command without options to see the thresholds. The levels, with the defaults, from worst to best:
- **Repeat offender:** `/escalation` stepped in 3 times in 90 days, or enough points for its kick
- **Concern:** enough points for a step in `/escalation`, or a timeout or kick in the last 90 days
- **Watch:** any infraction points, or a warning in the last 30 days
- **Neutral:** new here, or none of the others
- **Good standing:** 30 days in the server and no cases in the last 90 days
- **Outstanding:** 180 days in the server and no cases in the last 180 days
- **Pillar of the community:** 365 days in the server, no cases in that time, and 25 solved-answer credits

The first of the bad levels that fits counts. Each good level also needs the ones before it. Cases are warnings,
timeouts and kicks; notes don't count.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

### `banwatch`

**Usage:** `/standing banwatch <switch>`

> This isn't available yet.

With this on, looking at someone's standing sends their user ID to Banwatch, which answers with how many bans it
knows: only a number, no servers or reasons. Off by default. Banwatch doesn't have to be in your server.

Bans elsewhere weigh less than what happens here. However many there are, they lower the level by one step at most,
and never to *Concern* or *Repeat offender*. Someone who has been here for 180 days without a case in the last 90
days isn't lowered at all. When Banwatch doesn't answer, the number is left out.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

