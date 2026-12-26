---
layout: default
title: Modmail
parent: Commands
nav_order: 20
---

<h1>Modmail</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Members message your staff by DM; staff answer from a thread.


### `setup`

**Usage:** `/modmail setup <staff_role> <channel> <anonymous> <panel>`

> Members send the bot a DM, and it opens a private thread for your staff role. A member who shares more than one server
with modmail picks one from a list. What the member writes is passed on to the thread, and staff answer with `/reply`
or the Reply button.

Modmail is a ticket type called *Contact staff*. Change its name, button, first message or form with
`/ticket type`.

A member can send 10 messages a minute. Files up to 8 MB per message are passed on, bigger ones as a link.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `off`

**Usage:** `/modmail off`

> Members can no longer reach your staff by DM. Close the open conversations first. Blocks are kept.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `block`

**Usage:** `/modmail block <user> <reason>`

> The member can't start modmail conversations with this server, and what they write in an open one isn't passed on.
They aren't told that you blocked them; when they write, the bot says that it can't deliver their message. A block
stays until you lift it, and doesn't stop them from opening other tickets.

Permissions:
- The staff role for modmail, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

### `unblock`

**Usage:** `/modmail unblock <user>`

> Lifts a block and deletes it.

Permissions:
- The staff role for modmail, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

### `blocks`

**Usage:** `/modmail blocks`

> Lists who is blocked, since when, by whom and why.

Permissions:
- The staff role for modmail, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

### `reply`

**Usage:** `/reply <message> <file>`

> Sends your message to the member by DM, from a modmail thread, like its Reply button. Anything else you write in the
thread is an internal note that the member never gets.

The member sees your name and top role, or only *Staff of* the server if anonymous replies are on. If they can't get
your message, the bot tells you and gives your text back.

Permissions:
- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

