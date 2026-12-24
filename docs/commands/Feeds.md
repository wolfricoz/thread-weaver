---
layout: default
title: Feeds
parent: Commands
nav_order: 10
---

<h1>Feeds</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Post new videos, streams, posts and articles from elsewhere in your channels.


### `add`

**Usage:** `/feed add <source> <link> <channel> <role> <message>`

> Posts everything new in a channel. What is already there is not posted.

- **RSS / Atom:** the address of the feed, or of a website that has one.
- **YouTube:** new videos of a channel. Give its link or `@handle`. Whoever runs the bot has to switch this on.
- **Bluesky:** new posts of a profile, without replies and reposts. Give its link or handle.
- **Twitch:** a post when a channel goes live. Give its link or name.

Every item gets a card with its title, author and picture. `message` adds a text above it, with the placeholders `{title}`, `{link}`, `{author}`, `{server}` and `{member_count}`. With `{link}` in it, Discord shows its own preview of the page instead of the card.

The role is the only thing a feed can ping. You can only pick a role that you can mention in that channel yourself.

Free servers can have 5 feeds, checked every 15 minutes. Premium servers can have 50, checked every 5 minutes. When a feed can't be read 10 times in a row, or its channel is deleted, I pause it and tell you.

**Permissions:**
- Manage Server, or a staff group that can set up feeds
- Me: View Channel, Send Messages and Embed Links in the channel

---

### `edit`

**Usage:** `/feed edit <feed> <channel> <role> <message> <paused> <clear>`

> Changes what you fill in; the rest stays the same. The options are the same as for `/feed add`.

Use `paused: False` to let a feed go on after I paused it. After more than a day, it starts with what is new from then on. To follow something else, add a new feed.

**Permissions:**
- Manage Server, or a staff group that can set up feeds

---

### `remove`

**Usage:** `/feed remove <feed>`

> Deletes the feed. What was already posted stays. To stop for a while, use `/feed edit` with `paused: True`.

**Permissions:**
- Manage Server, or a staff group that can set up feeds

---

### `list`

**Usage:** `/feed list`

> Lists every feed with its channel, the role it pings, and when it was last checked or why it isn't.

When a server loses premium, its 5 oldest feeds go on and the others wait. Nothing is deleted.

**Permissions:**
- Manage Server, or a staff group that can set up feeds

---

### `test`

**Usage:** `/feed test <feed>`

> Posts the newest item in the feed's channel, the way it would normally look. The role is shown, but not pinged. This also works for a paused feed, to see whether it can be read again.

**Permissions:**
- Manage Server, or a staff group that can set up feeds

---

