---
layout: default
title: Afk
parent: Commands
nav_order: 1
---

<h1>Afk</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Tell people who mention you that you're away.


### `afk`

**Usage:** `/afk <message>`

> Marks you as away in this server. Whoever mentions you gets a reply with your message, at most once every few minutes per channel. Your next message in the server ends it, and shows you up to 20 messages that mentioned you. Use it again while you're away to change your message. If you don't write anything, it ends 30 days after you set it.

Servers can also show `[AFK]` in front of your nickname: staff switch that on with `/config toggles`, key `AFK_NICKNAME`. If the server has automod rules about words, invites or links, your message has to follow them.

**Permissions:**
- None, available to everyone.

---

