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

> Puts the permissions back exactly as they were before `/lock`, and cancels its timer. If panic mode or raid protection is on, the channel stays closed until that ends; I'll tell you.

**Permissions:**
- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it

---

