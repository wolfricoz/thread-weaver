---
layout: default
title: Boosts
parent: Commands
nav_order: 3
---

<h1>Boosts</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Choose what members get for boosting the server.


### `setup`

**Usage:** `/boost setup`

> Shows what boosters get, with a menu to change it.

**Extra roles.** Members get them while they boost, and lose them 3 days after their boost ends, unless they boost
again. The bot can't give roles that are above its own highest role, that have staff permissions or that have a
staff group, and you can only pick roles below your own highest role. When you take a role off the list, boosters
lose it. If a role couldn't be given, solve what the bot says and press *Give missing roles*.

**Thank-you message.** Pick a channel and the bot thanks each new booster there, next to Discord's own message.
Write your own text, use a saved embed (`/embed create`), or both. You can use the placeholders `{user}`,
`{user_name}`, `{user_id}`, `{server}`, `{member_count}`, `{boosts}` (how many boosts the server has) and `{level}`
(its boost level). It pings only the booster. Discord doesn't tell the bot about a member's second boost, so only
the first is thanked, and a boost that stopped for less than 3 days isn't thanked again.

**Automod.** To let boosters post what an automod rule stops for others, such as GIFs, pick your server's Server
Booster role as an exemption in that rule.

**Permissions:**
- `Manage Roles`, or a staff group that can set up booster perks

---

