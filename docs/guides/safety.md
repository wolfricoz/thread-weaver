---
layout: default
title: Safety
parent: Guides
nav_order: 5
---

# Safety: panic mode and protection

![The safety status, then panic mode is switched on and off again](../videos/safety.gif)

*`/safety status`, and panic mode on and off. Every channel gets its own permissions back.*

## In an emergency

1. **Run `/panic on`.** It starts at once: nobody can post in any channel, and nobody can join. Administrators can still write, and so
   can staff roles that a channel explicitly allows to.
2. **Solve the problem.**
3. **Run `/panic off`.** Every channel goes back to exactly how it was.

## Prepare your server

Do this before you need it. Only the server owner can do steps 1 and 2.

1. **Pick a channel for alerts** with `/safety alerts`. The owner also gets them by DM.
2. **Switch anti-nuke on** with `/antinuke switch`. It stops a staff account or bot that takes the server apart. Put bots that kick or
   ban on the trusted list first, with `/antinuke trust`, and drag the bot's role above your staff roles.
3. **Set up raid detection:** pick the channels where new members write with `/raid channel`, then use `/raid switch`.

## Good to know

- Anti-nuke and raid detection are off until you switch them on, and they never ban.
- The bot saves your channels once a day. `/snapshot restore` brings back deleted ones, but not their messages. Copies are kept for 7 days.
- Changes you make to a locked channel's permissions are lost when panic mode ends.
- `/permissions` copies channel permissions and uses templates, and `/permissions undo` takes a change back.
- With `/staffmode`, staff only get Manage Channels when they need it, for a short time.

Commands: [/safety, /antinuke, /raid, /panic, /snapshot](../commands/Safety.md), [/permissions](../commands/Permissions.md),
[/staffmode](../commands/StaffMode.md)
