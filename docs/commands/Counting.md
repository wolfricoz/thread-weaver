---
layout: default
title: Counting
parent: Commands
nav_order: 6
---

<h1>Counting</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Set up channels where members count together, and see how far they got.


### `setup`

**Usage:** `/counting setup <channel> <wrong_number> <ruined_role>`

> Members count up from 1 in this channel, one number per message, and never twice in a row.

- The right number gets a ✅.
- A wrong number gets a ❌ and the count starts again at 1. You can also have wrong numbers only deleted.
- A second number in a row by the same person is deleted; the count goes on.
- Messages that aren't a number are left alone.
- If the latest number is edited or deleted, I post it again.

Whoever ruins the count can get a role for 24 hours. It can't be a role with staff permissions.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard
- Me: View Channel, Send Messages, Add Reactions, Read Message History and Manage Messages in the channel, and
  Manage Roles for the role

---

### `settings`

**Usage:** `/counting settings <channel> <wrong_number> <ruined_role>`

> Shows how the channel works. With `wrong_number` or `ruined_role`, changes that; the count itself stays. Members who have the old role still lose it after their 24 hours.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard

---

### `reset`

**Usage:** `/counting reset <channel> <number>`

> Starts the count again at 1. With `number`, sets the count to that number, for example to put it back after a mistake, or when members went on counting while I was offline. The high score stays.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard

---

### `stop`

**Usage:** `/counting stop <channel>`

> Makes it an ordinary channel again. The messages stay, but the count and the high score are deleted.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard

---

### `stats`

**Usage:** `/counting stats`

> Shows the count and the high score of every counting channel you can see.

**Permissions:**
- None, available to everyone.

---

