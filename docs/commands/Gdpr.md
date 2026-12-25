---
layout: default
title: Gdpr
parent: Commands
nav_order: 15
---

<h1>Gdpr</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

See the data the bot stores about you, or have it deleted.


### `data`

**Usage:** `/gdpr data`

> Sends you a copy of everything the bot stores about you, on every server, in a direct message. If your direct
messages are closed, you get it here, where only you can see it.

**Permissions:**
- None, available to everyone. You can only see your own data.

---

### `removal`

**Usage:** `/gdpr removal`

> Deletes what the bot stores about you, on every server. You first see what will be deleted and what stays, and
have to confirm. It is deleted after 30 days; until then you can use this command again to cancel. Servers that
lose data about you are told.

Some things stay until their own time is up, because servers need them to keep their community safe: warnings and
other cases for 3 years, who used staff mode or decided on it for 1 year, roles that anti-nuke took for at most 90 days, and
who changed permissions for 7 days.

**Permissions:**
- None, available to everyone. You can only have your own data deleted.

---

