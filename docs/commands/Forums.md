---
layout: default
title: Forums
parent: Commands
nav_order: 14
---

<h1>Forums</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Forum management commands


### `add`

**Usage:** `/forum add`

> Adds the chosen forum channel for the bot, enabling the features the bot provides for forum channels.

Permissions:
- Manage guild

---

### `remove`

**Usage:** `/forum remove`

> Removes the chosen forum channel from the bot's database, disabling the features the bot provides for forum channels.

Permissions:
- Manage guild

---

### `patterns`

**Usage:** `/forum patterns <operation> <name> <pattern> <action>`

> Add / Remove / List patterns for forum threads.

Permissions:
- Manage guild
- Premium access

---

### `blacklist_word`

**Usage:** `/forum blacklist_word <operation> <word>`

> Adds/Removes a word to the forum blacklist [simple]

Permissions:
- Manage guild

---

### `reminder`

**Usage:** `/forum reminder <operation>`

> Sets a reminder for the selected forums, up to 2000 characters. Everytime a thread is opened, this reminder is posted.

Permissions:
- Manage guild

---

### `minimum_characters`

**Usage:** `/forum minimum_characters <operation> <character_count>`

> Adds/Removes a minimum character requirement for threads in the selected forums.

Permissions:
- Manage guild

---

### `duplicates`

**Usage:** `/forum duplicates <allow>`

> Allow or disallow duplicate threads in the selected forums. Duplicate threads are threads with the same starter message content. This is determined on a user basis, so different users can create threads with the same content without being considered duplicates.

Permissions:
- Manage guild
- Premium access

---

### `stats`

**Usage:** `/forum stats <forum>`

> Get stats for a forum

---

### `recover`

**Usage:** `/forum recover <forum>`

> Opens the archived posts of the forum you pick again, also if the bot doesn't do that by itself
(`RESTORE_ARCHIVED` in `/config toggles`). Posts that were closed on purpose, such as solved ones, stay closed.
It stops when the server has 950 open threads, because Discord allows 1,000. Nothing is deleted.

Permissions:
- Manage channels
- The bot needs View Channel, Read Message History and Manage Threads in the forum

---

### `copy`

**Usage:** `/forum copy <forum> <name>`

> Copy a forum with all settings!

---

### `copytags`

**Usage:** `/forum copytags <original_forum> <new_forum> <name>`

> Copy a forum with all settings!

---

### `solved`

**Usage:** `/forum solved <lock>`

> Sets up the solved workflow for the selected forums: finds (or offers to create) a Solved tag, and sets
whether solved posts are locked when they close.

Permissions:
- Manage guild

---

### `forum tagrule require`

**Usage:** `/forum tagrule require <forum> <minimum>`

> Requires at least this many tags. A forum has one such rule; setting it again replaces it.

Permissions:
- Manage guild

---

### `forum tagrule forbid`

**Usage:** `/forum tagrule forbid <forum> <tag1> <tag2> <tag3>`

> Forbids a combination of two or three tags; a post breaks the rule when it has all of them.

Permissions:
- Manage guild

---

### `forum tagrule autotag`

**Usage:** `/forum tagrule autotag <forum> <tag> <pattern>`

> Adds a tag to new posts whose title or first message matches the pattern, within Discord's 5-tag limit.

Permissions:
- Manage guild

---

### `forum tagrule alert`

**Usage:** `/forum tagrule alert <forum> <tag> <role> <channel> <cooldown>`

> Pings a role and/or posts in a staff channel when a post gets this tag, at most once per cooldown.

Permissions:
- Manage guild

---

### `forum tagrule remove`

**Usage:** `/forum tagrule remove <forum> <rule>`

> Removes one tag rule; its number is in the suggestions and in `/forum tagrule list`.

Permissions:
- Manage guild

---

### `forum tagrule list`

**Usage:** `/forum tagrule list <forum>`

> Lists the forum's tag rules with their numbers.

Permissions:
- Manage guild

---

### `nudge`

**Usage:** `/forum nudge <forum> <enabled> <ask_days> <stale_days> <close_days>`

> Turns the nudge ladder on or off for a forum. The author of a quiet post is asked whether they still need help;
without an answer the post gets the Stale tag, and later it's closed (not deleted). Any reply starts over. Solved,
pinned and locked posts are left alone. Turning it on creates a Stale tag if the forum has none.

Permissions:
- Manage guild

---

### `sla`

**Usage:** `/forum sla <forum> <enabled> <hours> <channel>`

> Alerts staff when a post in this forum waits too long for its first staff reply: one alert per post, and a daily
list of the posts still waiting. Only posts made after it's turned on count. Posts by staff and solved posts are
left alone. This is a premium feature.

Permissions:
- Manage guild

---

### `forum template add`

**Usage:** `/forum template add <forum> <question> <required>`

> Adds a question (up to 5). Once a forum has questions, authors of new posts must fill in the form: they get a
reminder after 10 minutes, and the post closes after 30. Staff are exempt.

Permissions:
- Manage guild

---

### `forum template remove`

**Usage:** `/forum template remove <forum> <number>`

> Removes a question. A forum without questions has no form.

Permissions:
- Manage guild

---

### `forum template list`

**Usage:** `/forum template list <forum>`

> Lists the form's questions with their numbers.

Permissions:
- Manage guild

---

### `add_all`

**Usage:** `/forum add_all`

> Adds all forums to the bot.

---

### `purge`

**Usage:** `/forum purge <forum> <notify_user> <archive>`

> Purge all threads in a forum, notify_user returns the contents of the thread to the user that started it.

Permissions:
- Manage guild

---

