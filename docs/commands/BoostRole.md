---
layout: default
title: BoostRole
parent: Commands
nav_order: 5
---

<h1>BoostRole</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Pick a role, or make your own, while you boost the server.


### `choose`

**Usage:** `/boostrole choose`

> For members who boost the server. Shows a menu with the roles that the server's staff chose, and you pick one of them. Picking another one swaps it, and *No role* takes it off.

- You can have a role from the list or a role of your own (`/boostrole set`), not both.
- When your boost ends, you lose the role after 3 days, unless you boost again.

Server staff choose the list with `/boost setup`.

**Permissions:**
- You boost the server
- Me: Manage Roles

---

### `set`

**Usage:** `/boostrole set <name> <colour> <icon> <remove_icon>`

> For members who boost the server. Pick a name (up to 50 characters), a colour and an icon for a role of your own. What you leave out stays as it is. You can change it once every 10 minutes.

- The name follows the server's word rules, and can't look like a staff role or copy another role.
- An icon needs a server with boost level 2. The bot doesn't keep the image.
- The role has no permissions. Discord shows the colour of your highest role that has one, so another role can go before it.
- When your boost ends, the role is deleted after 3 days, unless you boost again.
- You can have a role of your own or one from the server's list (`/boostrole choose`), not both. If you had one from the list, it's taken off.

Not every server has this: staff switch it on with `/boost setup`. They see in their log who made or changed a role.

**Permissions:**
- You boost the server
- Me: Manage Roles

---

### `remove`

**Usage:** `/boostrole remove`

> Takes off the role you picked with `/boostrole choose`, or deletes the role you made with `/boostrole set`. While you boost the server, you can pick or make a new one, if the server offers that.

**Permissions:**
- Me: Manage Roles

---

