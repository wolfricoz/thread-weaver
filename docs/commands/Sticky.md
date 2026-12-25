---
layout: default
title: Sticky
parent: Commands
nav_order: 34
---

<h1>Sticky</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Keep a message, such as the channel's rules, at the bottom of a channel.


### `set`

**Usage:** `/sticky set <channel>`

> Opens a form for the message: a text, one of your saved embeds (`/embed`), or both. A channel has one sticky message; using this again changes it.

When someone posts, I delete my copy and post it again below, at most once every 15 seconds. Messages by bots don't move it. It pings nobody.

Free servers can have 3 sticky messages. Premium has no limit, and can add link buttons.

**Permissions:**
- Manage Messages in the channel, or a staff group that can set up sticky messages there
- Me: View Channel, Send Messages and Read Message History in the channel, and Embed Links for an embed

---

### `remove`

**Usage:** `/sticky remove <channel>`

> Removes the sticky message and deletes my copy from the channel.

**Permissions:**
- Manage Messages in the channel, or a staff group that can set up sticky messages there

---

### `list`

**Usage:** `/sticky list`

> Shows which channels have a sticky message, and which of them are paused because the server no longer has premium. You only see the channels where you can change them.

**Permissions:**
- Manage Messages, or a staff group that can set up sticky messages

---

