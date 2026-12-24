---
layout: default
title: Staff
parent: Commands
nav_order: 28
---

<h1>Staff</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Decide which roles are staff, what they may do with the bot, and where.


### `staff group add`

**Usage:** `/staff group add <group> <role>`

> Members with the role may then use what the group allows. A role has one group; adding it to another moves it.

Without staff groups, Discord permissions such as Manage Messages decide who is staff. From the first group on, only
the server owner and roles with a group count, even while the Moderation module is off. Only `/permissions` stays
open to Administrators. Anyone who can hand out the role can hand out its staff group too.

Permissions:
- Server owner

---

### `staff group remove`

**Usage:** `/staff group remove <role> <role_id>`

> Without any staff group left, Discord permissions such as Manage Messages decide who is staff again. Deleting a role
on Discord doesn't remove its group here.

Permissions:
- Server owner

---

### `staff group allow`

**Usage:** `/staff group allow <group> <permission>`

> Adds a permission to the group. New features aren't given to existing groups by themselves; allow them here.

Permissions:
- Server owner

---

### `staff group deny`

**Usage:** `/staff group deny <group> <permission>`

> Takes a permission from the group.

Permissions:
- Server owner

---

### `staff group reset`

**Usage:** `/staff group reset <group>`

> Undoes every allow and deny, and adds new features the group has by default. Its roles and channels stay.

Permissions:
- Server owner

---

### `staff group limit`

**Usage:** `/staff group limit <group> <channel>`

> The first channel limits the group to it; run it again to add more. A channel includes its threads and posts.

Permissions:
- Server owner

---

### `staff group unlimit`

**Usage:** `/staff group unlimit <group> <channel>`

> With a channel, the group no longer works there. Without one, it works in every channel again.

Permissions:
- Server owner

---

### `staff group list`

**Usage:** `/staff group list`

> Shows each staff group with its roles, permissions and channels.

Permissions:
- Manage Server

---

