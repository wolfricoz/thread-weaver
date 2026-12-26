---
layout: default
title: Engagement
parent: Guides
nav_order: 10
---

# Engagement: counting, suggestions and a starboard

![The counting stats, then a new suggestion that staff approve](../videos/engagement.gif)

*The counting stats, and a suggestion that gets approved.*

## Suggestions

1. **Pick a forum** with `/suggestion setup`. The bot offers to make the tags *Pending*, *Approved*, *Denied* and *Implemented*.
2. **Members post an idea**, and vote with ✅ and ❌. Everyone has one vote and can change it.
3. **Staff decide** with `/suggestion approve`, `deny` or `implement`, with a reason. The voting closes and the author gets a DM.

## Counting

Pick a channel with `/counting setup`. Members count up from 1, and never twice in a row. After a wrong number the count starts again,
or you can have wrong numbers only deleted. `/counting stats` shows the count and the high score.

If something went wrong, put the count back with `/counting reset`.

## Starboard

Pick a channel with `/starboard setup`. Messages that get enough ⭐ are copied there, 3 by default. The author's own star doesn't count,
and messages from channels that not everyone on the starboard can see are never copied.

Commands: [/suggestion](../commands/Suggestions.md), [/counting](../commands/Counting.md), [/starboard](../commands/Starboard.md)
