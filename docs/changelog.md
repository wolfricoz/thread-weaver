---
layout: default
title: Changelog
nav_order: 9
---

# Changelog

A friendly summary of what's changed in Forum Manager. The newest version is at the top.

> This page is maintained by hand. When you ship a new build, add a short, plain-language entry here so server owners
> can see what's new.

## Next release: help forums

**New for everyone**

- **Buttons on every new post.** The bot posts a message with buttons to mark the post solved, close it, rename it or
  hand it over to someone else. The same is possible with `/post`, and staff can lock and unlock posts there.
- **Solved posts.** `/solved` marks a post solved and credits who helped. The post closes an hour later; `/reopen` undoes
  it. `/forum solved` sets up the Solved tag.
- **Similar posts.** New posts get a short list of similar ones, solved posts first.
- **Tag rules.** `/forum tagrule` can require or forbid tags, add tags automatically and alert staff.
- **Post forms.** `/forum template` asks authors up to five questions; the answers are pinned.
- **Quiet posts.** `/forum nudge` asks the author whether they still need help, then tags and closes the post.
- **Keep-alive.** `/keepalive` keeps threads, or every thread in a channel, from being archived. Free servers can keep
  25 threads open.
- **Staff groups.** With `/staff group`, the server owner decides which roles are staff, what they may do with the bot
  and in which channels. Without staff groups nothing changes: Discord permissions such as Manage Messages decide. This
  is part of the new **Moderation** module; switch it on with `/modules switch`.
- **Server logs.** The Logging module (`/modules switch`) posts logs to one channel, or to a channel per kind of log.
  Set it up with `/logging channel`; `/logging ignore` leaves channels, roles, members or bots out.
- **Setting changes.** The log of setting changes now also covers channels and roles set with `/config`, and shows
  channels and roles by name.
- **Embeds.** `/embed create` makes an embed with a form and a live preview. Save it by name, post it with `/embed post`,
  or use it in other features. [Placeholders](placeholders.md) such as `{user}` and `{server}` are filled in.
- **Autoresponders.** `/autoresponder add` lets the bot answer messages that contain, equal or start with a text, or match
  a regex, with a text or a saved embed. Limit them to channels and roles. Free servers can have 25; premium has no
  limit. This is part of the new **Automation** module; switch it on with `/modules switch`.
- **Tags.** `/tag` posts an answer that staff saved, as a text or an embed. Staff manage them with `/tags`. This is part of
  the Automation module too.
- **Help.** `/help` shows how to set up the bot and what every command does.

**New for premium servers**

- **Reply times.** `/forum sla` tells staff when a post waits too long for a staff reply, with a daily list.
- **Promotion.** `/promote`, or right-click a message and pick *Promote post*, shows a post in another channel or forum.

**Fixed**

- Restoring archived posts no longer reopens posts that were closed on purpose.
- The bot no longer keeps asking Discord for a log channel that was deleted.
- The forum automod log no longer pings the people and roles it mentions.
