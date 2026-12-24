---
layout: default
title: Logging
parent: Commands
nav_order: 17
---

<h1>Logging</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Choose where the server's logs are posted and what is left out of them.


### `channel`

**Usage:** `/logging channel <category> <channel>`

> Chooses the channel for a kind of log. Every kind without a channel of its own goes to the `default` channel, so
one channel is enough. Leave `channel` empty to stop using a separate channel, or leave both empty to see where
every log goes now.

Kicks, bans, and changes to channels, roles and the server come from Discord's audit log: give me **View Audit Log** for
those. If not everyone who can read a log can see the channel that something happened in, the entry only mentions that
channel, without its name or the details.

The moderation log is the same setting as `AUTOMOD_LOG` in `/config channels`, and the bot settings log the same
as `CHANGES_LOG`. Picking a channel for the bot settings log also switches it on, if it was off in `/config toggles`.

**Permissions:**
- `Manage Server`

---

### `ignore`

**Usage:** `/logging ignore <action> <channel> <role> <user> <target_id>`

> Leaves things out of the logs: what happens in a channel (or in every channel of a category), and what is done by
a member, a bot or everyone with a role. Changes to the bot's settings are always logged. Use `add` or `remove`, or
`list` to see what is ignored. To remove something that was deleted, use its ID from the list.

**Permissions:**
- `Manage Server`

---

