---
layout: default
title: BoostRole
parent: Commands
nav_order: 5
---

<h1>BoostRole</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Make your own role while you boost the server.


### `set`

**Usage:** `/boostrole set <name> <colour> <icon> <remove_icon>`

> For members who boost the server. Pick a name (up to 50 characters), a colour and an icon for a role of your own. What you leave out stays as it is. You can change it once every 10 minutes.

- The name follows the server's word rules, and can't look like a staff role or copy another role.
- An icon needs a server with boost level 2. The bot doesn't keep the image.
- The role has no permissions. Discord shows the colour of your highest role that has one, so another role can go before it.
- When your boost ends, the role is deleted after 3 days, unless you boost again.

Server staff see in their log who made or changed a role, and switch this on with `/boost setup`.

**Permissions:**
- You boost the server
- Me: Manage Roles

---

### `remove`

**Usage:** `/boostrole remove`

> Deletes the role you made with `/boostrole set`. While you boost the server, you can make a new one.

**Permissions:**
- Me: Manage Roles

---

