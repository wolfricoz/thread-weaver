---
layout: default
title: Permissions
parent: Commands
nav_order: 10
---

<h1>Permissions</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Copy, set and undo channel permissions, with a preview before anything changes.


### `permissions template create`

**Usage:** `/permissions template create <name> <channel>`

> Opens an editor: pick who, pick permissions, and press Allow, Deny or Neutral. A template can hold everyone, the
staff roles (`/staff group`) and single roles, but no members. A server can have 25 templates of its own.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `permissions template edit`

**Usage:** `/permissions template edit <name>`

> Opens the editor. Channels the template was applied to before don't change; apply it again for that. The built-in
templates can't be changed.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `permissions template delete`

**Usage:** `/permissions template delete <name>`

> Channels the template was applied to stay as they are.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `permissions template list`

**Usage:** `/permissions template list`

> Shows the built-in templates and the server's own.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `permissions template apply`

**Usage:** `/permissions template apply <name> <target> <inside>`

> You see what would change first, and confirm it. Built in are *read-only*, *staff-only* (the roles from
`/staff group`) and *hidden*. Channels that are synced to the category follow it, also without `inside`.

You can only hand out permissions you have in the channel yourself.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

