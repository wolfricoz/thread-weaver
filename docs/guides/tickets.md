---
layout: default
title: Tickets
parent: Guides
nav_order: 7
---

# Tickets: let members reach your staff

![A ticket panel is posted, a member opens a ticket, asks a question and closes it](../videos/tickets.gif)

*A member opens a ticket from the panel, asks something and closes it.*

## Make a panel

1. **Make the panel** with `/ticket panel create`: a text, a [saved embed](../commands/Embeds.md), or both.
2. **Add a kind of ticket** with `/ticket type add`. Each one is a button. Pick the staff role that answers, and the channel where the
   tickets go. That role must be able to see the channel.
3. **Post it** with `/ticket panel post`.
4. **Check it** with `/ticket setup`. If a ticket can't be opened, it says why.

In a text channel, every ticket is a private thread for the member and the staff role. In a forum it's a post that everyone who can see
the forum can read.

## Answer a ticket

- **Claim** shows who handles it. Others can still help.
- **Close** locks the thread. A ticket where nobody writes for 3 days closes by itself.
- **Reopen** works until 90 days after it closed.

## Good to know

- `/ticket type form` asks up to five questions before the ticket opens.
- `/ticket type message` changes the first message in the ticket.
- Members with Manage Threads in the channel can also read private tickets.
- With `/modmail setup`, members can send the bot a DM instead. Staff answer with `/reply`; anything else they write in that thread stays
  between staff.

Commands: [/ticket](../commands/Tickets.md), [/modmail and /reply](../commands/Modmail.md)
