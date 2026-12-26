---
layout: default
title: Automod
parent: Guides
nav_order: 3
---

# Automod: your first rule

![The list of automod rules, and the settings of the rule for invites](../videos/automod.gif)

*The list of rules, and the settings of one that deletes invites.*

## Make a rule

1. **Run `/automod rule add`** and pick the kind of rule, such as *invites* or *words*.
2. **Pick what happens.** Leave `action` empty to get what suits that kind of rule.
3. **Fill in the form**, then pick the channels and roles that the rule skips.

Not sure how strict to be? Start with *only log it* and read the moderation log for a few days. That is the only action that
doesn't delete the message.

## Good to know

- Staff are always skipped, and so are bots and the channels in `/config ignore`. Test a rule with an account that isn't staff.
- Warnings, timeouts and kicks by automod are cases, so they count for [escalation](moderation.md).
- If a message breaks several rules, only the strongest action happens.
- `/automod rule edit` changes a rule or turns it off for a while. `/automod rule remove` deletes it.
- `/automod infractions` shows which rules someone broke. What they wrote is never stored.

Commands: [/automod](../commands/AutoMod.md)
