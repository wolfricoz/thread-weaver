---
layout: default
title: Permissions
parent: Commands
nav_order: 18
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

### `copy`

**Usage:** `/permissions copy <source> <target> <target_2> <target_3> <target_4> <target_5> <replace> <inside> <only>`

> You see what would change first, and confirm it. By default the source's permissions are added: what a role or
member may do in the target is never taken away. With `replace` the target gets exactly the same permissions as the
source. Channels that are synced to a category in the change follow it, also without `inside`.

You can only hand out permissions you have in the channel yourself.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `sync`

**Usage:** `/permissions sync <target>`

> The same as Discord's *Sync Now* button, but for a whole category at once and with undo. The channels' own
permissions are replaced; you see what would change first, and confirm it.

You can only hand out permissions you have in the channel yourself.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `set`

**Usage:** `/permissions set`

> Opens a panel. Pick channels by category, type, name or one by one, pick roles and members, and set permissions to
allow, deny or neutral. *Preview* shows what would change, and you confirm it there. This is a premium feature.

You can only hand out permissions you have in the channel yourself.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

### `undo`

**Usage:** `/permissions undo`

> Restores the channels of the last change made with `/permissions` to how they were before it. You see what would
change first, and confirm it. Changes made in those channels since then are undone too. Run it again to go one
change further back.

Permissions:
- Administrator, or a staff group that may change channel permissions

---

