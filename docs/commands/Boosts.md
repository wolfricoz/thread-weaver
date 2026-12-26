---
layout: default
title: Boosts
parent: Commands
nav_order: 6
---

<h1>Boosts</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Choose what members get for boosting the server.


### `setup`

**Usage:** `/boost setup`

> Shows what boosters get, with a menu to change it.

**Extra roles.** Every member who boosts gets all of these, and loses them 3 days after their boost ends, unless they
boost again. The bot can't give roles that are above its own highest role, that have staff permissions or that have a
staff group, and you can only pick roles below your own highest role. When you take a role off the list, boosters
lose it. If a role couldn't be given, solve what the bot says and press *Give missing roles*.

**Roles to pick from.** Pick up to 25 of your roles, and each booster can take one of them with `/boostrole choose`,
swap it or drop it. The rules are the same as for extra roles: they lose it 3 days after their boost ends, or when you
take it off the list. Use roles that are only for this: a booster who got one of them in another way loses it too. A
role is an extra role or one to pick, not both. If a role gets staff permissions later, nobody can pick it any more,
and boosters who have it keep it until you take it off the list or their boost ends.

**Thank-you message.** Pick a channel and the bot thanks each new booster there, next to Discord's own message.
Write your own text, use a saved embed (`/embed create`), or both. You can use the placeholders `{user}`,
`{user_name}`, `{user_id}`, `{server}`, `{member_count}`, `{boosts}` (how many boosts the server has) and `{level}`
(its boost level). It pings only the booster. Discord doesn't tell the bot about a member's second boost, so only
the first is thanked, and a boost that stopped for less than 3 days isn't thanked again.

**A role of their own.** Off by default, because Discord allows 250 roles on a server. Press *Allow boosters' own roles*
and pick the role that they go under, and boosters can make their own role with `/boostrole set`. It has no permissions,
and is deleted 3 days after their boost ends. The bot's highest role must be above the one you pick. Pick a role below
your staff roles: Discord doesn't let staff time out or kick a member whose highest role is above theirs. Every change is
in the moderation log, and you can delete a role by hand. When you switch this off, roles that exist stay until the boost
ends or the booster removes them, but nobody can change them. A booster has a role from the list or their own, not both.

**Automod.** To let boosters post what an automod rule stops for others, such as GIFs, pick your server's Server
Booster role as an exemption in that rule.

**Permissions:**
- `Manage Roles`, or a staff group that can set up booster perks

---

