---
layout: default
title: Roles
parent: Guides
nav_order: 9
---

# Roles: let members pick their own

![A role panel is posted, and a member gets a role with a button](../videos/roles.gif)

*The panel is posted, and a member gets a role with a button.*

## Make a role panel

1. **Make the panel** with `/rolepanel create`. Choose buttons or a dropdown, and how members can pick.
2. **Add the roles** with `/rolepanel role add`, up to 25.
3. **Post it** with `/rolepanel post`.

## How members can pick

| Mode | What it does |
|------|--------------|
| **Normal** | Pick a role to get it, pick it again to lose it |
| **One role** | Picking another one swaps it |
| **Limit** | At most a number of the panel's roles |
| **Add only** | Members can't remove the roles here |
| **Remove only** | Members can only remove the roles here |

With a required role, only members who have that role can use the panel.

## Good to know

- Each role has to be below your highest role and below the bot's.
- Roles with staff permissions can't be on a panel.
- A posted panel is updated when you change it. Members keep the roles they have.
- `/rolepanel list` shows which roles members can't get, and why.

Commands: [/rolepanel](../commands/RolePanels.md)
