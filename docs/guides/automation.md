---
layout: default
title: Automation
parent: Guides
nav_order: 8
---

# Automation: saved and automatic answers

![The list of tags, a tag that posts the rules, and an automatic answer to a question](../videos/automation.gif)

*A tag posts the rules, and the bot answers a question by itself.*

## Tags: answers that members post

1. **Make one** with `/tags create`, for example `rules`.
2. **Fill in the answer:** a text, a [saved embed](../commands/Embeds.md), or both.
3. **Anyone can post it** with `/tag`.

## Autoresponders: answers the bot gives by itself

1. **Run `/autoresponder add`.** Give it a name, and the text or regex that a message has to match.
2. **Fill in the answer**, and pick channels and roles if it shouldn't work everywhere.

## Good to know

- `contains` also finds your text inside a longer word. For a whole word, use a regex such as `\bword\b`.
- Set a cooldown, so the same answer isn't posted over and over.
- [Placeholders](../placeholders.md) such as `{user}` and `{server}` are filled in for you.
- To stop an autoresponder for a while, turn it off with `/autoresponder edit`.

Commands: [/tags and /tag](../commands/Tags.md), [/autoresponder](../commands/Autoresponders.md)
