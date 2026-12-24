---
layout: default
title: Embeds
parent: Commands
nav_order: 11
---

<h1>Embeds</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Make embeds with a form and live preview, save them by name, and post or reuse them.


### `create`

**Usage:** `/embed create <name>`

> Opens a private preview with buttons for the texts, the images and up to 25 fields. The preview changes with
everything you fill in. Nobody else sees it until you save it and post it.

You can use placeholders in the texts: `{user}`, `{user_name}`, `{user_id}`, `{server}` and `{member_count}`.
Images are links that start with https://.

**Permissions:**
- `Manage Server`, or a staff group that can make embeds

---

### `edit`

**Usage:** `/embed edit <name>`

> Opens the same form as `/embed create`. Messages that were already posted don't change; everything the bot posts
with this embed from now on does.

**Permissions:**
- `Manage Server`, or a staff group that can make embeds

---

### `preview`

**Usage:** `/embed preview <name>`

> Shows the embed to you alone, with the placeholders filled in with your own name.

**Permissions:**
- `Manage Server`, or a staff group that can make embeds

---

### `post`

**Usage:** `/embed post <name> <channel>`

> Posts the embed as a message from the bot. `{user}` becomes you. You need to be able to write in the channel
yourself.

**Permissions:**
- `Manage Server`, or a staff group that can make embeds

---

### `delete`

**Usage:** `/embed delete <name>`

> Deletes the embed for good, after asking you to confirm. Messages that were already posted stay. An embed that a tag
or autoresponder uses can't be deleted until that is changed.

**Permissions:**
- `Manage Server`, or a staff group that can make embeds

---

### `list`

**Usage:** `/embed list`

> Lists the server's saved embeds, with what uses each one.

**Permissions:**
- `Manage Server`, or a staff group that can make embeds

---

