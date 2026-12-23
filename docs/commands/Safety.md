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

### `switch`

**Usage:** `/antinuke switch <state>`

> Anti-nuke watches Discord's audit log for a staff account or bot that takes the server apart: deleting channels or
roles, kicking, banning or pruning members, making webhooks, handing out staff permissions, or adding bots. Past a
limit it takes all their roles and alerts you. It's off until you switch it on. It never bans.

It ignores you, me, and everyone on the trusted list. Put bots that kick or ban, such as Banwatch, on that list first.
I can only take roles that are below my own, so drag my role above your staff roles.

Permissions:
- Server owner
- The bot needs View Audit Log and Manage Roles, and Kick Members if it should kick

---

### `status`

**Usage:** `/antinuke status`

> Shows what anti-nuke watches, at which number it steps in and what it then does, who is trusted, and which staff roles
and bots it can't stop.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `trust`

**Usage:** `/antinuke trust <user>`

> Anti-nuke ignores everything a trusted member or bot does, so keep this list short: if their account is stolen, it
won't step in.

Permissions:
- Server owner

---

### `untrust`

**Usage:** `/antinuke untrust <user>`

> Anti-nuke counts what they do again.

Permissions:
- Server owner

---

### `limit`

**Usage:** `/antinuke limit <threat> <number>`

> The defaults are 3 deleted channels, 3 deleted roles, 5 kicks, 5 bans and 5 new webhooks, and 1 for pruning, handing
out staff permissions and adding a bot.

Permissions:
- Server owner

---

### `response`

**Usage:** `/antinuke response <threat> <response>`

> By default anti-nuke takes all their roles. You and the alert channel hear about it in every case, with a button to
give the roles back.

Permissions:
- Server owner

---

### `restore`

**Usage:** `/antinuke restore <user>`

> The same as the button under the alert. Nobody can do this for themselves, and the roles must be below your own
highest role, unless you're the server owner.

Permissions:
- Server owner, or a staff group that may give roles back (Administrator while there are no staff groups)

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

