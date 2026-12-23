---
layout: default
title: Suggestions
parent: Commands
nav_order: 24
---

<h1>Suggestions</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Pick a forum where members vote on every post, and decide on the suggestions.


### `setup`

**Usage:** `/suggestion setup <forum>`

> Every new post in this forum gets a message with ✅ and ❌ buttons, and the tag *Pending*. Members have one vote and can change it. Posts that are already there stay as they are, but you can decide on them.

I offer to create the tags *Pending*, *Approved*, *Denied* and *Implemented* if the forum doesn't have them. A server has one suggestions forum; picking another one replaces it.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard
- Me: View Channel, Send Messages in Threads, Read Message History and Manage Threads in the forum, and Manage
  Channels to create the tags

---

### `stop`

**Usage:** `/suggestion stop`

> New posts are ordinary posts again. Suggestions that are already there keep their votes, and you can still decide on them.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard

---

### `approve`

**Usage:** `/suggestion approve <reason> <post>`

> Gives the post the tag *Approved*, posts the reason in it, closes the voting and tells the author in a DM.

**Permissions:**
- Manage Messages or Manage Server, or a staff group that can decide on suggestions

---

### `deny`

**Usage:** `/suggestion deny <reason> <post>`

> Gives the post the tag *Denied*, posts the reason in it, closes the voting and tells the author in a DM.

**Permissions:**
- Manage Messages or Manage Server, or a staff group that can decide on suggestions

---

### `implement`

**Usage:** `/suggestion implement <reason> <post>`

> Gives the post the tag *Implemented*, posts the reason in it, closes the voting and tells the author in a DM.

**Permissions:**
- Manage Messages or Manage Server, or a staff group that can decide on suggestions

---

