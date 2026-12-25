---
layout: default
title: StaffMode
parent: Commands
nav_order: 33
---

<h1>StaffMode</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Staff mode: staff get extra permissions for a short time, with approval and a limit on deleting.


### `request`

**Usage:** `/staffmode request <duration> <reason>`

> If the server wants approval, your request goes to everyone who can approve it. Without an answer within 15 minutes it's
denied. You get the Staff mode role for the time you chose, and it comes off by itself.

What you do in staff mode is noted, and a summary goes to the moderation log. If you delete too many channels, roles or
webhooks, your staff mode ends at once.

Permissions:
- A staff role that the server owner chose with `/staffmode requester`

---

### `extend`

**Usage:** `/staffmode extend <duration> <reason>`

> Needs approval again, if the server wants approval. All together staff mode can't last longer than the server's maximum.

Permissions:
- Someone in staff mode

---

### `end`

**Usage:** `/staffmode end <member>`

> The Staff mode role comes off at once. This also withdraws your open request, or denies someone else's.

Permissions:
- Your own: nothing
- Someone else's: server owner or an approver

---

### `endall`

**Usage:** `/staffmode endall`

> Takes the Staff mode role from everyone, and denies every open request. Staff can ask again after this; switch staff
mode off to prevent that.

Permissions:
- Server owner

---

### `delete`

**Usage:** `/staffmode delete <channel>`

> For servers with strict mode on. Nobody can see the channel any more, and it's deleted 24 hours later. Until then the
server owner and approvers can undo it. It counts for the delete cap. This is a premium feature.

Permissions:
- Someone in staff mode
- The bot needs Manage Channels and Manage Permissions in the channel

---

### `undo`

**Usage:** `/staffmode undo <channel>`

> The channel gets back the permissions it had, so everyone who could see it can see it again. The button under the
alert does the same.

Permissions:
- Server owner or an approver

---

### `setup`

**Usage:** `/staffmode setup <role> <channel>`

> Staff don't need Manage Channels all day. With staff mode they ask for it when they need it, someone approves, and they
get the **Staff mode** role for 15 minutes, 1 hour or 4 hours. I make that role; it can never have Administrator.

Someone in staff mode who deletes too many channels, roles or webhooks loses the role at once, and I bring the channels
back. After this, take the powerful permissions away from your normal staff roles: staff mode can't do that for you.

Permissions:
- Server owner
- The bot needs Manage Roles, View Audit Log, and every permission that staff mode gives

---

### `switch`

**Usage:** `/staffmode switch <state>`

> Off ends everyone's staff mode at once. The settings stay.

Permissions:
- Server owner

---

### `requester`

**Usage:** `/staffmode requester <action> <role>`

> Members with one of these roles can use `/staffmode request`.

Permissions:
- Server owner

---

### `channel`

**Usage:** `/staffmode channel <channel>`

> Requests always go to everyone who can approve them by DM, and also to this channel if you pick one.

Permissions:
- Server owner

---

### `approval`

**Usage:** `/staffmode approval <state>`

> On by default. Nobody can approve their own request, and a request that nobody answers within 15 minutes is denied.

Permissions:
- Server owner

---

### `approver`

**Usage:** `/staffmode approver <action> <member>`

> You can always approve. A member you name here can approve at once, without a waiting period.

Permissions:
- Server owner

---

### `approverrole`

**Usage:** `/staffmode approverrole <role>`

> Members can approve once they have had the role for the waiting period: 24 hours, or more if you choose so. When someone
gets the role, you get an alert.

Permissions:
- Server owner

---

### `waiting`

**Usage:** `/staffmode waiting <hours>`

> Someone who gets hold of a staff account could give themselves the approver role. The waiting period gives you time to
notice, so it can only go up.

Permissions:
- Server owner

---

### `cap`

**Usage:** `/staffmode cap <deletions> <minutes>`

> 2 within 10 minutes by default. One more, and their staff mode ends and I bring back the channels they deleted. Roles
and webhooks count, but can't be brought back. The cap can't be switched off.

Permissions:
- Server owner
- The bot needs View Audit Log and Manage Channels

---

### `maximum`

**Usage:** `/staffmode maximum <duration>`

> 1 hour by default. Staff choose a duration up to this when they ask.

Permissions:
- Server owner

---

### `permissions`

**Usage:** `/staffmode permissions <choice>`

> **channels** by default: Manage Channels. Your own templates (`/permissions template create`) work too: staff mode then
allows everything that the template allows to anyone. Only permissions for channels count, so never Administrator.

Only pick a set with Manage Roles if your staff need it: with it, someone can also manage roles that are below theirs.

Permissions:
- Server owner

---

### `protect`

**Usage:** `/staffmode protect <action> <channel>`

> Nobody in staff mode can change or delete a protected channel: Discord itself blocks it. Good for your rules,
announcements and logs. New channels in a protected category are protected too.

It doesn't take away what someone can do through their other roles.

Permissions:
- Server owner
- The bot needs Manage Channels and Manage Permissions in the channel

---

### `strict`

**Usage:** `/staffmode strict <state>`

> The Staff mode role then loses Manage Channels and Manage Permissions. Staff use `/staffmode delete` instead: it hides a
channel, and deletes it 24 hours later unless you or an approver undo it. This is a premium feature.

Permissions:
- Server owner

---

### `status`

**Usage:** `/staffmode status`

> Shows the settings, and whether anything is wrong with the Staff mode role.

Permissions:
- Server owner, an approver, or a member who may ask for staff mode

---

