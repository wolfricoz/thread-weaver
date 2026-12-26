---
layout: default
title: Core
parent: Guides
nav_order: 1
---

# Core: setting up

![The module list, the permission check and the start of /setup](../videos/core.gif)

*`/modules list`, `/config permissioncheck` and `/setup`.*

## Set up your server

1. **Make a channel for the logs** that only staff can see. The bot doesn't make channels or roles for you.
2. **Run `/setup`.** Pick a set, or the modules you want. You see what your choice does before anything is switched on.
3. **Answer what each module needs.** You can skip any page and come back later: what is set already stays.
4. **Run `/config permissioncheck`.** It shows what is missing or wrong, and how to fix it.

You need Manage Server. A few questions are only for the server owner, such as staff roles and anti-nuke.

## Good to know

- `/modules switch` switches one module on or off. A module that is off keeps its settings.
- Set your time zone with `/config timezone`. The weekly digest and scheduled locks use it.
- `/config ignore` keeps the bot out of the threads of a channel or forum.
- `/help` explains every command.
- You can do the same on the [web dashboard](../dashboard.md).

Commands: [/setup](../commands/Setup.md), [/config](../commands/Config.md), [/modules](../commands/Modules.md)
