---
layout: default
title: Tags
parent: Commands
nav_order: 36
---

<h1>Tags</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Saved answers: members post them with /tag, staff manage them with /tags.


### `create`

**Usage:** `/tags create <name>`

> Asks for the answer: a text, a saved embed (`/embed create`) or both. The texts can have the placeholders
`{user}` (whoever uses the tag), `{user_name}`, `{user_id}`, `{server}` and `{member_count}`.

**Permissions:**
- `Manage Messages`, or a staff group that can make tags

---

### `edit`

**Usage:** `/tags edit <name>`

> Opens the same form as `/tags create`, with the current answer filled in.

**Permissions:**
- `Manage Messages`, or a staff group that can make tags

---

### `delete`

**Usage:** `/tags delete <name>`

> Deletes the tag for good. Messages that were already posted stay.

**Permissions:**
- `Manage Messages`, or a staff group that can make tags

---

### `list`

**Usage:** `/tags list`

> Lists every tag on this server.

**Permissions:**
- `Manage Messages`, or a staff group that can make tags

---

### `tag`

**Usage:** `/tag <name>`

> Posts the text or embed that staff saved under this name. Everyone can use it. It pings nobody but you, and only
where the text says `{user}`.

---

