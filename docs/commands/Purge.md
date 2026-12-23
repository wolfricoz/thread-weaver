---
layout: default
title: Purge
parent: Commands
nav_order: 20
---

<h1>Purge</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Delete many messages at once.


### `purge`

**Usage:** `/purge <amount> <channel> <user> <bots> <text> <regex> <attachments> <links> <embeds> <newer_than> <older_than>`

> Deletes up to 1,000 messages. First you see how many messages it is about, with a few examples; nothing is deleted until you confirm. With more than one filter, only messages that fit all of them are deleted.

- I look at the newest 5,000 messages at most. With `older_than`, I start looking at that point.
- Messages older than 14 days are deleted one by one, about 15 per minute. If I'm restarted meanwhile, run the command again for the rest.
- Pinned messages and the first message of a forum post are never deleted.
- The moderation log shows who used it and how many messages were deleted, not what they said.

**Permissions:**
- Manage Messages, or a staff group that can delete many messages, in the channel itself; you also have to be able to read it
- Me: View Channel, Read Message History and Manage Messages in the channel

---

