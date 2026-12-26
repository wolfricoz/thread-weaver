---
layout: default
title: Network
parent: Commands
nav_order: 24
---

<h1>Network</h1>
<h6>version: 0.5: Alpha</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Link the servers you own, to share roles and announcements (premium).


### `create`

**Usage:** `/network create <name>`

> Starts a network with this server as its home. Add your other servers with `/network add`, up to 25 in total. All servers in a network have the same owner, and a server can be in one network.

The home server's premium covers the whole network. When it ends, the network pauses until you renew it; nothing is deleted. The Networks module must be on in every server that takes part.

This is not the same as a ban network in Banwatch: you set that up there.

**Permissions:**
- Server owner
- Premium

---

### `add`

**Usage:** `/network add <server>`

> Adds another server to the network this server is in. You must own both servers, and the bot must be in both. If a server gets another owner later, the bot takes it out of the network.

Switch the Networks module on in the other server too, with `/modules switch` there.

**Permissions:**
- Owner of both servers
- Premium in the network's home server

---

### `remove`

**Usage:** `/network remove <server>`

> Takes another server out of the network this server is in. Roles that members already have stay. To take this server out, use `/network leave`.

**Permissions:**
- Server owner

---

### `leave`

**Usage:** `/network leave`

> Takes this server out of its network. Roles that members already have stay. The home server can't leave: use `/network delete` there.

**Permissions:**
- Server owner

---

### `delete`

**Usage:** `/network delete`

> Deletes the network that this server is the home of, after asking you to confirm. Every server leaves it. Roles that members already have stay.

**Permissions:**
- Server owner, in the home server

---

### `info`

**Usage:** `/network info`

> Shows the network this server is in, and whether it works: the home server's premium, and per server whether the bot can do its work there. Only the owner, and staff in the home server, see which servers are in it.

**Permissions:**
- Administrator, or a staff group that can post network announcements

---

### `network rolesync add`

**Usage:** `/network rolesync add <home_role> <server> <target_role>`

> Makes a role pair, in the home server: members with the first role here get the second role in the other server, and lose it there when they lose the role here or leave this server. It goes one way: changes in the other server do nothing here. Two roles can give the same role; a member then keeps it while they have either.

Members who already have the role here get the other one now, in the background. You see how far it is. What the bot misses while it's offline, it gives within an hour after.

The bot doesn't keep a list of who got a role from it. So a member who loses the role here also loses the other one if staff there gave it by hand, and nobody loses a role because you make or remove a pair.

If members verify with AgeVerifier in the other server, pick that role there with `/network verified` first. They then get synced roles after they verified.

Roles that make someone staff can't be synced: roles with staff permissions or a staff group. The verified role, roles managed by Discord or a bot, and roles that boosters made can't be either. A server can have 25 pairs.

**Permissions:**
- Server owner, in the home server
- Premium
- Me: Manage Roles in the other server, with my highest role above the one I give

---

### `network rolesync remove`

**Usage:** `/network rolesync remove <pair>`

> Removes a role pair, in the home server. Members keep the role they have in the other server, because the bot can't tell who got it from the pair.

**Permissions:**
- Server owner, in the home server

---

### `network rolesync list`

**Usage:** `/network rolesync list`

> Shows every role pair of the network, in the home server, and why a pair doesn't work if there is a problem.

It also counts members who have the other role without a role here that gives it. Staff there gave it to them, or they lost the role here while the bot was offline or the network was paused. The bot can't tell which, so it leaves them alone.

**Permissions:**
- Server owner, in the home server

---

### `verified`

**Usage:** `/network verified <role>`

> Sets the verified role of this server. Members only get roles from the network here once they have it, so AgeVerifier can verify them first. It also can't be in a role pair. Leave `role` empty if members don't have to verify here; members who were waiting then get their roles within an hour.

If the role is deleted, nobody gets synced roles here until you pick another one. A member who loses the verified role keeps the roles they have.

**Permissions:**
- Server owner

---

### `channel`

**Usage:** `/network channel <channel>`

> Sets the channel where this server gets announcements from its network. Every server picks its own; a server without one gets no announcements. Run this in the home server too, if it should get them.

**Permissions:**
- Administrator, or a staff group that can post network announcements
- Me: View Channel and Send Messages in that channel, and Embed Links for announcements with an embed

---

### `announce`

**Usage:** `/network announce`

> Writes one announcement for every server in the network, from the home server. You fill in a text, the name of a saved embed from this server, or both. `{server}` becomes the name of the server that gets it, and `{member_count}` how many members it has.

You see a preview first, and which servers can't get it and why. You can change the words for single servers. Nothing is posted until you press the button. After that you get a list of where it was posted and where not.

Announcements never ping anyone, and the bot doesn't store them. Each server chooses its channel with `/network channel`.

**Permissions:**
- Administrator, or a staff group that can post network announcements, in the home server
- Premium
- Me: View Channel and Send Messages in each announcement channel, and Embed Links for an embed

---

