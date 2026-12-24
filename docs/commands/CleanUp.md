---
layout: default
title: CleanUp
parent: Commands
nav_order: 5
---

<h1>CleanUp</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>




### `abandoned`

**Usage:** `/cleanup abandoned <operation>`

> Toggle the removal of threads from users that left. Disabled by default

Permissions:
- Manage guild
- Premium access

---

### `old`

**Usage:** `/cleanup old <operation> <days>`

> Toggle the removal of threads after a x amount of days per forum. Disabled by default

Permissions:
- Manage guild
- Premium access

---

### `inactivity`

**Usage:** `/cleanup inactivity <operation> <days>`

> Toggle the removal of threads after a x amount of days of inactivity per forum. Disabled by default

Permissions:
- Manage guild
- Premium access

---

### `regex`

**Usage:** `/cleanup regex <operation> <pattern> <days>`

> Deletes messages that match a regex once they are older than a number of days, such as pings that are no longer needed. The posts stay, and so do their opening messages and pinned messages. At most 100 messages per post are deleted each time the clean-up runs. A forum can have one regex; a new one replaces it.

Permissions:
- Manage guild
- Premium access

---

### `missing_starter`

**Usage:** `/cleanup missing_starter <operation>`

> Toggle the removal of threads with missing starter message. Disabled by default

Permissions:
- Manage guild
- Premium access

---

