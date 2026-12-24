---
layout: default
title: Lock
parent: Commands
nav_order: 16
---

<h1>Lock</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Make a channel read-only, and open it again.


### `lock`

**Usage:** `/lock <channel> <duration> <reason> <message>`

> Members can still read, but not post, react, start threads or talk. Staff roles that the channel explicitly allows to post, and Administrators, can still do that. `/unlock` puts the permissions back exactly as they were.

With `duration` it opens by itself, also when I was restarted in between. Lock a channel again to change how long it lasts. A channel in a locked category that was locked already stays locked for the longer of the two.

To lock the whole server, use `/panic on`.

**Permissions:**
- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
- Me: View Channel, Manage Channels and Manage Roles, and the permissions that I take away

---

### `unlock`

**Usage:** `/unlock <channel> <message>`

> Puts the permissions back exactly as they were before `/lock`, and cancels its timer. A channel that a schedule locked opens too, until its next hours begin (`/schedule lock`). If panic mode or raid protection is on, the channel stays closed until that ends; I'll tell you.

**Permissions:**
- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it

---

### `schedule lock add`

**Usage:** `/schedule lock add <lock> <unlock> <channel> <days> <lock_message> <unlock_message>`

> The channel becomes read-only at the lock time and opens at the unlock time, the same way as `/lock` and `/unlock`. An unlock time that is earlier than the lock time is on the next day: Friday from 22:00 to 07:00 ends on Saturday.

Times are in this server's time zone (`/config timezone`), also in summer time. If I was offline when a channel had to lock or open, I do it when I'm back. `/unlock` opens a channel early; it locks again the next time.

Free servers can have 3 scheduled locks. Premium has no limit.

**Permissions:**
- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
- Me: View Channel, Manage Channels and Manage Roles, and the permissions that I take away

---

### `schedule lock remove`

**Usage:** `/schedule lock remove <schedule>`

> Removes the schedule. If it keeps the channel locked at this moment, the channel opens.

**Permissions:**
- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it

---

### `schedule lock list`

**Usage:** `/schedule lock list`

> Shows which channels lock at which hours, when that happens next, and which schedules are paused because the server no longer has premium. You only see the channels that you can lock.

**Permissions:**
- Manage Channels, or a staff group that can lock channels

---

