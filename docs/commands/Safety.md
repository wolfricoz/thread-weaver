---
layout: default
title: Safety
parent: Commands
nav_order: 30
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
I can only take roles that are below my own, so drag my role above your staff roles. When you switch it on, you see
which roles have dangerous permissions and how many members have each.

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

> The same as the button under the alert. It works for 90 days after the roles were taken; after that you have to give
them by hand. Nobody can do this for themselves, and the roles must be below your own highest role, unless you're the
server owner.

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

### `switch`

**Usage:** `/raid switch <state>`

> Raid detection steps in when many members join, or many messages are posted, within seconds. It locks the channels
you picked, pauses invites, times out new members who write something, and alerts you. It ends by itself after a
quiet period and puts everything back. It's off until you switch it on, and it never bans: use Banwatch's `/mass_ban`
for that.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)
- The bot needs Manage Roles, Manage Channels, Manage Server and Timeout Members

---

### `status`

**Usage:** `/raid status`

> Shows when raid detection steps in and what it then does.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `channel`

**Usage:** `/raid channel <action> <channel>`

> Pick the channels where new members can write. In a raid they become read-only, and afterwards they get their own
permissions back.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `settings`

**Usage:** `/raid settings <joins> <seconds> <messages> <timeout> <quiet> <panic>`

> Fill in only what you want to change. On a busy server, set `messages` well above what is normal within 10 seconds.
New members are those who joined during the raid or in the hour before it.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `end`

**Usage:** `/raid end`

> Opens the locked channels again, exactly as they were, and resumes the invites if I paused them. Members who were
timed out stay timed out.

Permissions:
- Server owner, or a staff group that may use panic mode (Administrator while there are no staff groups)

---

### `list`

**Usage:** `/snapshot list`

> While the Safety module is on, I save once a day which channels there are, with their category, permissions, settings
and forum tags. I also do that when anti-nuke steps in, together with the channels that were just deleted. Messages
are not in it. A copy is deleted after 7 days.

Permissions:
- Administrator, or a staff group that the server owner gave this

---

### `restore`

**Usage:** `/snapshot restore <snapshot>`

> Makes the channels again that were deleted since the copy was made, with their category, permissions, settings and
forum tags. You see which ones before anything happens. Channels that still exist are never changed.

Messages and posts can't come back. To Discord they are new channels, so settings that used the old ones have to be
set again. `/config permissioncheck` shows which.

Permissions:
- Administrator, or a staff group that the server owner gave this
- The bot needs Manage Channels and Manage Roles

---

