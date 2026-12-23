---
layout: default
title: AutoMod
parent: Commands
nav_order: 2
---

<h1>AutoMod</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Rules that check every message, and who broke them.


### `automod rule add`

**Usage:** `/automod rule add <kind> <action> <duration>`

> Asks for the settings of that kind of rule, then shows the rule with menus for the channels and roles it skips. You
can have several rules of the same kind, for example a list of words that is only logged and one that gets a
timeout. Without an `action` you get what suits the kind of rule.

**Kinds of rule:** words and regexes, invites to other servers, links, phishing links, mass mentions, floods, repeated
messages, capitals, emoji, attachments, zalgo and invisible text, spam bots (the same image several times), and
channels for only media or only text.

Every action except *only log it* also deletes the message. Warnings, timeouts and kicks are cases: they show in
`/history` and count for `/escalation`. If a message breaks several rules, only the strongest action happens.

Rules check new and edited messages, also in threads. They skip staff (the staff permission `automod.exempt`;
without staff groups: Manage Messages, Manage Channels or Manage Server), bots, webhooks and the channels in
`/config ignore`. Hits go to the moderation log. The checks you set per forum with `/forum` run as well.

**Permissions:**
- The staff permission `automod.manage`; without staff groups: Manage Server
- The bot needs Manage Messages, and Timeout Members or Kick Members for those actions

---

### `automod rule edit`

**Usage:** `/automod rule edit <rule> <action> <duration>`

> Changes what you fill in, then shows the rule with menus for the channels and roles it skips, and buttons to change
its settings or turn it off or on.

**Permissions:**
- The staff permission `automod.manage`; without staff groups: Manage Server

---

### `automod rule remove`

**Usage:** `/automod rule remove <rule>`

> Removes a rule for good. To stop it for a while, use `/automod rule edit` and turn it off. What members did stays in
their history.

**Permissions:**
- The staff permission `automod.manage`; without staff groups: Manage Server

---

### `automod rule list`

**Usage:** `/automod rule list`

> Lists this server's rules with what each one does. The checks per forum are in `/forum`.

**Permissions:**
- The staff permission `automod.manage`; without staff groups: Manage Server

---

### `infractions`

**Usage:** `/automod infractions <user>`

> Lists the automod rules someone broke, newest first: which rule, where, when and what happened. What they wrote is
never stored. The latest ones are also in `/history`. Only you see the answer.

**Permissions:**
- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members

---

### `retention`

**Usage:** `/automod retention <days>`

> After this many days, automod forgets that someone broke a rule. It's a year if you never set it, and at most two
years. What led to a warning, timeout or kick is kept for as long as that case. Older ones are deleted once a day.

**Permissions:**
- The staff permission `automod.manage`; without staff groups: Manage Server

---

