---
layout: default
title: Networks
parent: Guides
nav_order: 15
---

# Networks: link your servers

![/network info in a server without a network, and /network create without premium](../videos/networks.gif)

*A server that isn't in a network. Making one needs premium, so here the bot refuses.*

## Link your servers

You need to own every server, and [premium](../premium.md) for the home server only.

1. **Switch the Networks module on** in each server, with `/modules switch`.
2. **Start the network** in your main server with `/network create`. That server is its home.
3. **Add your other servers** with `/network add`, up to 25 in total.
4. **Check it** with `/network info`.

## Share roles

`/network rolesync add`, in the home server, makes a pair: whoever has the first role here gets the second role in the other server, and
loses it there when they lose it here. It only works in that direction.

If members have to verify in the other server, pick that role there first, with `/network verified`. They then get their roles after they
verified.

## Post an announcement everywhere

1. **Pick a channel in each server** with `/network channel`. A server without one gets no announcements.
2. **Write it once** in the home server with `/network announce`. You see a preview first, and can change the words for a single server.

Announcements never ping anyone.

Commands: [/network](../commands/Network.md)
