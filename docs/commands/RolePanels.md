---
layout: default
title: RolePanels
parent: Commands
nav_order: 22
---

<h1>RolePanels</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Build panels where members pick their own roles with buttons or a dropdown.


### `rolepanel role add`

**Usage:** `/rolepanel role add <panel> <role> <label> <emoji> <description> <position>`

> Puts a role on the panel, up to 25. For a role that is already on it, this changes what you fill in. The posted panel is
updated.

The role has to be below your highest role and below the bot's. Roles with staff permissions or a staff group can't be
on a panel. This is checked again whenever a member picks the role.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

### `rolepanel role remove`

**Usage:** `/rolepanel role remove <panel> <role>`

> Takes a role off the panel, also one that was deleted from the server. Members keep the role if they have it.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

### `create`

**Usage:** `/rolepanel create <title> <description> <style> <mode> <limit> <required_role> <channel>`

> Makes a panel. Add roles to it with `/rolepanel role add`, then post it with `/rolepanel post`.

Modes:
- Normal: pick a role to get it, pick it again to lose it
- One role: picking another one swaps it
- Limit: at most a number of the panel's roles
- Add only: members can't remove the roles here
- Remove only: members can only remove the roles here

With a required role, only members who have that role can use the panel, in any mode.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

### `edit`

**Usage:** `/rolepanel edit <panel> <title> <description> <style> <mode> <limit> <required_role>`

> Changes what you fill in and keeps the rest. The posted panel is updated. Members keep the roles they have, also when
the new mode allows fewer. If the panel has a role that isn't below your highest role, you can't change it.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

### `post`

**Usage:** `/rolepanel post <panel> <channel>`

> Posts the panel. If it was posted before, the old message is removed. You need to be able to post in the channel
yourself, and every role on the panel has to be below your highest role.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

### `delete`

**Usage:** `/rolepanel delete <panel>`

> Deletes the panel and its posted message. Members keep the roles they picked.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

### `list`

**Usage:** `/rolepanel list <panel>`

> Lists the server's panels and where they are. Pick a panel to see its roles, and which ones members can't get and why.

Permissions:
- Manage Roles, or a staff group that can build role panels

---

