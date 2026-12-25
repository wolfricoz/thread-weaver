---
layout: default
title: Tickets
parent: Commands
nav_order: 40
---

<h1>Tickets</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Tickets: members press a button and get a thread with your staff.


### `ticket panel create`

**Usage:** `/ticket panel create <text> <embed> <channel>`

> Makes a panel. Add ticket types to it with `/ticket type add`: each one is a button. Then post it with
`/ticket panel post`.

Give it a text, a saved embed (`/embed create`), or both. You can use the placeholders `{server}` and
`{member_count}`.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket panel edit`

**Usage:** `/ticket panel edit <panel> <text> <embed>`

> Replaces both: leave the text or the embed out and it goes. The posted panel is updated.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket panel post`

**Usage:** `/ticket panel post <panel> <channel>`

> Posts the panel. If it was posted before, the old message is removed. You need to be able to post in the channel
yourself.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket panel delete`

**Usage:** `/ticket panel delete <panel>`

> Deletes the panel, its posted message and its ticket types. Close its open tickets first.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket type add`

**Usage:** `/ticket type add <panel> <name> <staff_role> <channel> <emoji> <public>`

> Adds a ticket type, up to 25 per panel. Its button appears on the posted panel.

- With a text channel, each ticket is a private thread for the member and the staff role.
- With a forum, each ticket is a post that everyone who can see the forum can read. If everyone on the server can
  see it, you have to confirm that with `public`.

The staff role must be able to see the channel, and the bot must be able to mention the role: that is how staff get
into a ticket. On Discord, members with Manage Threads in the channel can also open every private thread. The reply
tells you who that is.

A member can have one open ticket of each type. Add questions with `/ticket type form`, and change the first message
with `/ticket type message`.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket type edit`

**Usage:** `/ticket type edit <type> <name> <staff_role> <channel> <emoji> <panel> <public>`

> Changes what you fill in and keeps the rest. The posted panel is updated. Tickets that are already open stay where
they are, and a new staff role isn't added to their threads.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket type form`

**Usage:** `/ticket type form <type>`

> Opens a form with room for five questions. Members answer them before the ticket opens, and the answers are posted in
it. End a question with *(optional)* if they can skip it. Empty all fields for no form.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket type message`

**Usage:** `/ticket type message <type>`

> Opens a form for the first message in the ticket. Leave it empty for the default text. You can use the
[placeholders](../placeholders.md) and `{ticket}`, the ticket's number. Below your text, the bot always tells the
member who can read the ticket and what is kept of it.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket type remove`

**Usage:** `/ticket type remove <type>`

> Takes its button off the panel. Close its open tickets first. Closed tickets stay on Discord, but can't be reopened.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket transcripts on`

**Usage:** `/ticket transcripts on <stored>`

> This isn't available yet.

When a ticket closes, I make a transcript: one file with everything that was said and the images, that opens in a
browser. It is stored encrypted for the period you pick, posted in a channel if you want, and sent to the member. In
modmail, the member's copy never has your internal notes.

You first read what your server agrees to, and accept that with a button. If those terms change, you are asked again,
and there are no new transcripts until then. Only tickets that are opened after this get a transcript, because members
are told about it when they open one.

Permissions:
- Manage Server

---

### `ticket transcripts off`

**Usage:** `/ticket transcripts off`

> This isn't available yet.

Tickets that close from now on get no transcript, also if they are open now. The transcripts you have stay until their
time is over. Delete one sooner with `/ticket transcripts delete`.

Permissions:
- Manage Server

---

### `ticket transcripts settings`

**Usage:** `/ticket transcripts settings <channel> <stored> <dm> <no_channel>`

> This isn't available yet.

Changes what happens with transcripts, once they are switched on with `/ticket transcripts on`. Use it without options
to see the settings.

Transcripts are stored for 5 years at most. Members are told how long when they open a ticket, so a longer period only
counts for new tickets. A shorter one also counts for the transcripts you have, but none of those is deleted in the
first 30 days. To keep single tickets longer, use `/ticket transcripts mark`.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

### `ticket transcripts delete`

**Usage:** `/ticket transcripts delete <ticket> <reason> <images_only>`

> This isn't available yet.

Deletes it at once, and also its file in your transcript channel. This can't be undone, and the ticket never gets a new
transcript. With `images_only`, the text stays and the images are gone, also from the file in your channel. A copy that
the member got by DM is theirs and stays, and so does the ticket's thread.

Who did it, when and why is kept for a year. Members with Manage Server can read that on the dashboard.

Permissions:
- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.

---

### `ticket transcripts mark`

**Usage:** `/ticket transcripts mark <keep> <reason> <ticket> <member>`

> This isn't available yet.

Keeps a transcript for longer than your server's period, up to 10 years after the ticket closed. Only do this for
tickets you really need, such as for a dispute that goes on. After 5 years, only members with Manage Server can read it.

The member can read your reason with `/gdpr data`. If they ask for their data to be deleted, a mark isn't enough to keep
the transcript: you are told, and decide again. When premium ends, your server's own period counts again, and nothing is
deleted in the first 30 days.

Permissions:
- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.

---

### `ticket transcripts unmark`

**Usage:** `/ticket transcripts unmark <ticket> <member>`

> This isn't available yet.

Your server's own period counts again. If that is over already, the transcript is deleted after 30 days. To delete it
now, use `/ticket transcripts delete`.

Permissions:
- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.

---

### `ticket transcripts review`

**Usage:** `/ticket transcripts review`

> This isn't available yet.

When a member uses `/gdpr removal`, the transcripts of their tickets are deleted too, within a month. You are told in
your moderation log and the server's owner by DM. Here you can mark the ones you need, with the reason: evidence for
moderation, a dispute or legal claim, or another reason that you write down. The member is told what you keep and why.

A transcript of a ticket that the evidence of a moderation case names, such as `ticket #12`, is kept by itself. You can
let it go here. What you keep is still deleted when the time that you store transcripts is over.

Permissions:
- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.

---

### `close`

**Usage:** `/ticket close <reason>`

> Closes the ticket you use it in, like its Close button. The thread is locked and archived, and stays on Discord. A
ticket where nobody writes for 3 days closes by itself.

Permissions:
- The member who opened the ticket
- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

### `claim`

**Usage:** `/ticket claim`

> Marks you as the one handling the ticket you use it in, like its Claim button. The ticket and the log show it, and
others can still help.

Permissions:
- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

### `unclaim`

**Usage:** `/ticket unclaim`

> Releases the ticket you use it in, like its Unclaim button.

Permissions:
- Whoever claimed the ticket
- For someone else's ticket: Manage Server, or a staff group that can release tickets

---

### `reopen`

**Usage:** `/ticket reopen <number>`

> Opens a closed ticket again, like its Reopen button. That works until 90 days after it closed, and not while the
member has another open ticket of the same kind.

Permissions:
- The member who opened the ticket
- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets

---

### `setup`

**Usage:** `/ticket setup`

> Lists every panel with its ticket types, where their tickets go and who handles them. If a type can't be opened, it
says why.

Permissions:
- Manage Server, or a staff group that can set up tickets

---

