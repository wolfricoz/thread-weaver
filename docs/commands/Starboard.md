---
layout: default
title: Starboard
parent: Commands
nav_order: 23
---

<h1>Starboard</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Copy the messages that members star the most to one channel.


### `setup`

**Usage:** `/starboard setup <channel> <stars> <emoji>`

> Messages with enough ⭐ reactions are copied to this channel: the author, the text, the first picture and a link. The count is kept up to date, and the copy goes when the message has too few stars again or is deleted. A starred forum post is shown as a whole: its title, tags, first message and number of replies.

- The author's own star doesn't count.
- Messages from age-restricted channels only go to an age-restricted starboard.
- Messages from channels that not everyone on the starboard can see are never copied, and neither are private threads.

Use the command again to change something; what you leave out stays the same. Copies that are already there stay in their channel.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard
- Me: View Channel, Send Messages, Embed Links and Read Message History in the starboard, and View Channel and Read
  Message History where members write

---

### `stop`

**Usage:** `/starboard stop`

> Nothing new is copied, and the number of stars is no longer updated. The copies stay, but one still goes when its message is deleted.

**Permissions:**
- Manage Server, or a staff group that can set up counting, suggestions and the starboard

---

