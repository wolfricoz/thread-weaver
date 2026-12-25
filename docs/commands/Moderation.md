---
layout: default
title: Moderation
parent: Commands
nav_order: 21
---

<h1>Moderation</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Warn, time out and kick members, write notes, and look up cases.


### `view`

**Usage:** `/case view <number>`

> Shows a case: the member, the moderator, the reason, the evidence and any earlier reasons. Only you see the answer.
Cases are deleted 3 years after they were opened.

Permissions:
- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members

---

### `edit`

**Usage:** `/case edit <number> <reason> <evidence> <file>`

> Changes the reason; the old one stays visible in `/case view`. Evidence is added to what is there. The change goes
to the moderation log, and the member isn't told. You can't change a case about yourself.

Permissions:
- The staff permission `cases.edit`; without staff groups: Manage Messages or Timeout Members

---

### `delete`

**Usage:** `/case delete <number>`

> Deletes a case with its evidence and earlier reasons, after you confirm. That can't be undone. It doesn't lift a
timeout, and the entry in the moderation log stays. The number isn't used again.

Permissions:
- The staff permission `cases.delete`; without staff groups: Manage Server

---

### `require_reason`

**Usage:** `/case require_reason <required>`

> With this on, `/warn`, `/timeout` and `/kick` refuse to run without a reason. Off by default.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

### `message`

**Usage:** `/case message <action> <send>`

> Members get a DM when they are warned, timed out or kicked. Use `send` to switch one off or on, or leave it empty to
change the text in a form. The text can use `{user}`, `{user_name}`, `{user_id}`, `{server}`, `{member_count}` and
`{reason}`, and for a timeout also `{duration}` and `{until}`. An empty text brings the default back.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

### `add`

**Usage:** `/escalation add <points> <action> <duration>`

> Warnings, timeouts and kicks give a member points for 30 days (see `/escalation points`). When a new case takes them
to this many points, I time them out or kick them, as a case of its own. For example: a timeout of `1h` at 3 points,
`1d` at 6, and a kick at 9. A step at the same number of points is replaced.

Each step happens once when it's reached, and again if the points drop below it and come back. A case that passes
several steps only does the highest. Members who already have the points are left alone. The automatic case itself
gives no points.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

### `remove`

**Usage:** `/escalation remove <points>`

> Nothing happens at that number of points anymore. Punishments that were already given stay.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

### `points`

**Usage:** `/escalation points <case_type> <points>`

> By default a warning is 1 point, a timeout 2 and a kick 3. Set all three to 1 to simply count cases. It also changes
what the cases of the last 30 days are worth, but nobody is punished until they get a new case.

Permissions:
- The staff permission `cases.settings`; without staff groups: Manage Server

---

### `list`

**Usage:** `/escalation list`

> Shows what happens at how many points, and how many points each kind of case gives.

Permissions:
- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members

---

### `warn`

**Usage:** `/warn <member> <reason> <evidence> <file>`

> Gives a member a warning. It gets a case number, goes to the moderation log, and the member gets a DM with the
reason (see `/case message`). A file is kept in the moderation log.

You can't warn yourself, the server owner, or anyone whose highest role isn't below yours.

Permissions:
- The staff permission `cases.warn`; without staff groups: Manage Messages or Timeout Members

---

### `timeout`

**Usage:** `/timeout <member> <duration> <reason> <evidence> <file>`

> Stops a member from writing, reacting and joining voice channels for a while: 1 minute to 28 days, such as `30m`,
`12h`, `7d` or `1d 12h`. It replaces a timeout they already have. It gets a case number, goes to the moderation
log, and the member gets a DM.

Permissions:
- The staff permission `cases.timeout`; without staff groups: Timeout Members
- The bot needs Timeout Members, and a role above the member's

---

### `kick`

**Usage:** `/kick <member> <reason> <evidence> <file>`

> Removes a member from the server. They can join again with an invite. It gets a case number, goes to the
moderation log, and the member gets a DM just before.

Permissions:
- The staff permission `cases.kick`; without staff groups: Kick Members
- The bot needs Kick Members, and a role above the member's

---

### `note`

**Usage:** `/note <user> <text> <evidence> <file>`

> Saves a note as a case. It isn't a punishment and the member isn't told. It shows in `/history` and in the
moderation log.

Permissions:
- The staff permission `cases.note`; without staff groups: Manage Messages or Timeout Members

---

### `history`

**Usage:** `/history <user>`

> Lists every warning, timeout, kick and note about someone, newest first. Only you see the answer. Use `/case view`
for everything about one case.

Permissions:
- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members

---

