---
layout: default
title: Autoresponders
parent: Commands
nav_order: 4
---

<h1>Autoresponders</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Choose which messages the bot answers by itself, and with what.


### `add`

**Usage:** `/autoresponder add <name> <match> <pattern> <cooldown> <channel> <role>`

> Asks for the answer: a text, a saved embed (`/embed create`) or both. The texts can have the placeholders
`{user}`, `{user_name}`, `{user_id}`, `{server}` and `{member_count}`. Afterwards you can pick channels and roles.

`contains` also finds the text inside a longer word; for whole words, use a regex such as `\bword\b`. A message
gets one answer: from the oldest autoresponder that matches and isn't waiting for its cooldown. Bots get no
answer, and the answer pings nobody but the author. Messages that the forum automod removes are not answered.

Free servers can have 25 autoresponders; premium servers have no limit.

**Permissions:**
- `Manage Server`, or a staff group that can manage autoresponders

---

### `edit`

**Usage:** `/autoresponder edit <name> <match> <pattern> <cooldown>`

> Changes what you fill in, then shows the autoresponder with menus for its channels and roles, and buttons to change
the answer or turn it off or on.

**Permissions:**
- `Manage Server`, or a staff group that can manage autoresponders

---

### `remove`

**Usage:** `/autoresponder remove <name>`

> Removes it for good. To stop it for a while, use `/autoresponder edit` and turn it off.

**Permissions:**
- `Manage Server`, or a staff group that can manage autoresponders

---

### `list`

**Usage:** `/autoresponder list`

> Lists the autoresponders in the order they are tried, with what each one looks for.

**Permissions:**
- `Manage Server`, or a staff group that can manage autoresponders

---

