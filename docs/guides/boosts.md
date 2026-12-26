---
layout: default
title: Boosts
parent: Guides
nav_order: 12
---

# Boosts: thank your boosters

![The booster settings, and a preview of the thank-you message](../videos/boosts.gif)

*The booster settings, and a preview of the thank-you message.*

## Choose what boosters get

Run `/boost setup`. Everything is in one menu:

1. **Extra roles** that every booster gets.
2. **Roles to pick from.** Each booster can take one of them, with `/boostrole choose`.
3. **A thank-you message.** Pick a channel, write your own text or use a [saved embed](../commands/Embeds.md), and press **Preview**.
4. **A role of their own**, with a name and colour they choose. This is off by default.

## Good to know

- Boosters lose these roles 3 days after their boost ends.
- The bot's highest role must be above the roles it gives, and they can't have staff permissions.
- If a role couldn't be given, solve what the bot says and press **Give missing roles**.
- If boosters can make their own role, let those roles go below your staff roles. Otherwise staff can't time out or kick them.
- Next to the usual [placeholders](../placeholders.md), the message can use `{boosts}` and `{level}`.

Commands: [/boost](../commands/Boosts.md), [/boostrole](../commands/BoostRole.md)
