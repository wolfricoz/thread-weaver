---
layout: default
title: Forums
parent: Commands
nav_order: 5
---

<h1>Forums</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Forum management commands


### `add`

**Usage:** `/forum add`

> Adds the chosen forum channel for the bot, enabling the features the bot provides for forum channels.

Permissions:
- Manage guild

---

### `remove`

**Usage:** `/forum remove`

> Removes the chosen forum channel from the bot's database, disabling the features the bot provides for forum channels.

Permissions:
- Manage guild

---

### `patterns`

**Usage:** `/forum patterns <operation> <name> <pattern> <action>`

> Add / Remove / List patterns for forum threads.

Permissions:
- Manage guild
- Premium access

---

### `blacklist_word`

**Usage:** `/forum blacklist_word <operation> <word>`

> Adds/Removes a word to the forum blacklist [simple]

Permissions:
- Manage guild

---

### `reminder`

**Usage:** `/forum reminder <operation>`

> Sets a reminder for the selected forums, up to 2000 characters. Everytime a thread is opened, this reminder is posted.

Permissions:
- Manage guild

---

### `minimum_characters`

**Usage:** `/forum minimum_characters <operation> <character_count>`

> Adds/Removes a minimum character requirement for threads in the selected forums.

Permissions:
- Manage guild

---

### `duplicates`

**Usage:** `/forum duplicates <allow>`

> Allow or disallow duplicate threads in the selected forums. Duplicate threads are threads with the same starter message content. This is determined on a user basis, so different users can create threads with the same content without being considered duplicates.

Permissions:
- Manage guild
- Premium access

---

### `stats`

**Usage:** `/forum stats <forum>`

> Get stats for a forum

---

### `recover`

**Usage:** `/forum recover <forum>`

> Recover archived posts

---

### `copy`

**Usage:** `/forum copy <forum> <name>`

> Copy a forum with all settings!

---

### `copytags`

**Usage:** `/forum copytags <original_forum> <new_forum> <name>`

> Copy a forum with all settings!

---

### `add_all`

**Usage:** `/forum add_all`

> Missing Documentation

---

### `purge`

**Usage:** `/forum purge <forum> <notify_user> <archive>`

> Purge all threads in a forum, notify_user returns the contents of the thread to the user that started it.

---

