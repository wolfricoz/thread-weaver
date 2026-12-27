---
layout: default
title: Dev
parent: Commands
nav_order: 10
---

<h1>Dev</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>




### `reload`

**Usage:** `/dev reload`

> Reloads the environment variables from the .env file.

**Permissions:**
- `Bot Owner`

---

### `add_staff`

**Usage:** `/dev add_staff <user> <role>`

> [DEV] Adds a user to the bot's staff team with a specified role.

**Permissions:**
- `Bot Owner`

---

### `stop`

**Usage:** `/dev stop`

> [DEV] Shuts down the bot.

**Permissions:**
- `Bot Owner`

---

### `remove_staff`

**Usage:** `/dev remove_staff <user>`

> [DEV] Removes a user from the bot's staff team.

**Permissions:**
- `Developer`

---

### `leave_server`

**Usage:** `/dev leave_server <guildid>`

> [DEV] Leave a server

---

### `dev beta add`

**Usage:** `/dev beta add <server>`

> [DEV] Adds a server to the beta, so its modules work on the beta bot. The server has to add the beta bot first. On any other bot this command only says that it isn't the beta bot.

**Permissions:**
- `Developer`

---

### `dev beta remove`

**Usage:** `/dev beta remove <server>`

> [DEV] Takes a server out of the beta: its modules stop working on the beta bot at once. Its settings stay.

**Permissions:**
- `Developer`

---

### `dev beta list`

**Usage:** `/dev beta list`

> [DEV] Shows which servers are in the beta.

**Permissions:**
- `Developer`

---

### `dev standing off`

**Usage:** `/dev standing off <user>`

> [DEV] Turns member standing off for someone who objected to it, on every server. Staff who look them up see that it is off because they objected, instead of a level. Warnings and other cases stay as they are.

**Permissions:**
- `Bot Owner`

---

### `dev standing on`

**Usage:** `/dev standing on <user>`

> [DEV] Turns member standing back on for someone, and forgets that they objected.

**Permissions:**
- `Bot Owner`

---

### `dev standing list`

**Usage:** `/dev standing list`

> [DEV] Shows for whom member standing is off, and since when.

**Permissions:**
- `Bot Owner`

---

