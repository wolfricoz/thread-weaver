---
layout: default
title: Safety
parent: Commands
nav_order: 20
---

<h1>Safety</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Protects the server: lock everything at once in an emergency, and get alerts.


### `status`

**Usage:** `/safety status`

> Shows whether panic mode is on, where alerts go, and which permissions I'm missing to protect the server.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `alerts`

**Usage:** `/safety alerts <channel>`

> Alerts about attacks and panic mode go to the server owner by DM, and to this channel. Pick one that only staff can
see.

Permissions:
- Server owner

---

### `on`

**Usage:** `/panic on`

> Starts at once, without asking. Nobody can post, react, start threads or talk in any channel, and nobody can join.
Administrators can still write, and so can staff roles that a channel explicitly allows to. `/panic off` puts every
channel back exactly as it was, also after I was restarted.

Channels made during panic mode aren't locked, unless their category is: run `/panic on` again for those. Changes
that are made to a locked channel's permissions are lost when panic mode ends.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `off`

**Usage:** `/panic off`

> Puts the permissions of every channel back exactly as they were before panic mode, and resumes the invites if I paused
them. If something couldn't be restored, you see what and why; run it again to try the rest.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `maximum`

**Usage:** `/panic maximum <hours>`

> Without a maximum, which is the default, panic mode lasts until someone ends it. A new maximum also counts for panic
mode that is on now, from when it started.

Permissions:
- Server owner

---

