---
layout: default
title: Forums
parent: Guides
nav_order: 2
---

# Forums: a help forum

![A new post gets buttons and a similar post, is renamed and then marked solved](../videos/forums.gif)

*A member asks a question, renames the post and marks it solved.*

## Set up a help forum

1. **Add the forum** with `/forum add`.
2. **Set up solved posts** with `/forum solved`. The bot looks for a *Solved* tag, or offers to make one.
3. **Try it:** make a post. The bot answers with buttons, and with similar posts that were solved before.

## What members can do

- **Mark solved**, with the button or `/solved`. They can pick who helped. The post closes an hour later; `/reopen` undoes it.
- **Rename, close or hand over** their own post, with the buttons or `/post`.

## More for your forum

- `/forum template add` asks up to five questions on every new post.
- `/forum tagrule require`, `forbid`, `autotag` and `alert` are rules for tags.
- `/forum nudge` asks the author of a quiet post whether they still need help, and closes the post later if nobody answers.
- `/keepalive add` stops a thread from being archived.
- `/forum minimum_characters` and `/forum blacklist_word` check new posts. They need the [Automod](automod.md) module too.

Commands: [/forum](../commands/Forums.md), [/post](../commands/Posts.md), [/solved and /reopen](../commands/Solved.md),
[/keepalive](../commands/KeepAlive.md), [/cleanup](../commands/CleanUp.md)
