---
layout: default
title: Config
parent: Commands
nav_order: 8
---

<h1>Config</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Commands for configuring the bot


### `channels`

**Usage:** `/config channels <option> <channel>`

> Channel configuration for Community Weaver. This command allows you to set the channels used by the bot for various features. For example, you can set the channel where the bot will log automod actions.

**Permissions:**
- `Manage Server`

---

### `roles`

**Usage:** `/config roles <option> <role>`

> This command allows you to set the roles used by the bot for various features. For example, you can set the staff role that the bot will ping for thread updates or the role authorized to manage forum automod actions.

**Permissions:**
- `Manage Server`

---

### `toggles`

**Usage:** `/config toggles <key> <action>`

> This command allows you to enable or disable various features of the bot.
You can turn things on or off to best suit your server's needs.

**Permissions:**
- You'll need the `Manage Server` permission to use this command.

---

### `ignore`

**Usage:** `/config ignore <action> <channel>`

> Makes Community Weaver fully ignore the threads in a forum or text channel: no automod, no reminders, no thread pings, no automatic cleanup and no archive recovery. Use `add` or `remove` with a channel, or `list` to see which channels are ignored.

**Permissions:**
- `Manage Server`

---

### `permissioncheck`

**Usage:** `/config permissioncheck`

> Checks everything the modules that are on need: my permissions on the server and in the channels you picked, the roles
I hand out, and settings that point to something that was deleted. You see what is wrong and how to fix it. Only you
see the answer; problems in channels that you can't see yourself are only counted.

It also lists the roles with dangerous permissions, such as Administrator or Manage Roles, and how many members have
each.

**Permissions:**
- `Manage Server`

---

### `timezone`

**Usage:** `/config timezone <zone>`

> Sets the server's time zone, for everything the bot does at a set time. Summer time is handled for you. Without a time zone, the bot uses UTC. Leave `zone` empty to see the time zone and the bot's clock.

**Permissions:**
- `Manage Server`

---

