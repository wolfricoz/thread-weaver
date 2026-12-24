---
layout: default
title: KeepAlive
parent: Commands
nav_order: 17
---

<h1>KeepAlive</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Keep threads, or every thread in a channel, from being archived.


### `add`

**Usage:** `/keepalive add <target>`

> Keeps a thread open: when Discord archives it, the bot opens it again. With a channel or forum, this goes for
every thread in it. Closing a kept-alive thread by hand also opens it again, so remove it here first. Solved posts
and posts closed with the bot stay closed. The forum clean-up settings still apply.

Free servers can keep 25 threads open; premium servers have no limit.

Permissions:
- Manage threads

---

### `remove`

**Usage:** `/keepalive remove <target> <target_id>`

> Discord archives the thread again after its normal quiet time.

Permissions:
- Manage threads

---

### `list`

**Usage:** `/keepalive list`

> Lists the kept-alive threads and channels.

Permissions:
- Manage threads

---

