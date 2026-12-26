---
layout: default
title: Homepage
nav_order: 1
---
# Community Weaver

Community Weaver (formerly Forum Manager) helps you run a community server. It keeps forums tidy, protects the server, and does the everyday things: moderation, logs, tickets, roles and more. You switch on only what you need.

**[All modules](modules.md)** shows everything the bot can do, with a link to each command, and the **[guides](guides.md)** show how to set each module up, with a video. Below are some of its features.

---

## Getting started

Run `/setup` in your server. Pick a preset or the modules you want, and the bot asks only what each one needs. Everything
can also be done on the [web dashboard](dashboard.md), and `/config permissioncheck` shows what is still missing.

![The module list, the permission check and the start of /setup](videos/core.gif)

---

## Features

### Smart Cleanup
The cleanup suite automates forum maintenance based on specific triggers:
* **Inactive Threads:** Automatically remove or archive threads after a defined period of inactivity.
* **Orphaned Content:** Clean up threads from users who have left the server or threads missing their original starter message.
* **Pattern Matching:** Use regex to delete old messages in forum posts that contain specific pings or content patterns.

### Proactive Automod
Maintain high-quality discussions with automated filters that catch low-effort or repetitive posts ([guide](guides/automod.md)):
* **Content Filtering:** Blacklist specific words or use advanced pattern matching to flag and act on prohibited phrases.
* **Quality Control:** Enforce minimum character requirements to prevent low-effort or "one-word" threads.
* **Duplicate Prevention:** Detect and block repetitive threads from the same user to keep the forum feed unique.

### Help forums
Tools that keep a support or feedback forum tidy, each optional per forum ([guide](guides/forums.md)):
* **Solved posts:** The author, staff or helpers mark a post solved and credit who helped. Similar solved posts are suggested on new posts.
* **Post buttons:** Authors can close, rename or hand over their own post.
* **Post forms:** Ask up to five questions on every new post; the answers are pinned.
* **Tag rules:** Require, forbid or automatically add tags, and alert staff when a tag is used.
* **Quiet posts:** Ask the author whether they still need help, then tag and close the post.
* **Keep-alive:** Keep chosen threads, or whole channels of threads, from being archived.
* **Reply times (Premium):** Tell staff about posts without a staff reply, with a daily list.
* **Promotion (Premium):** Show a good post in another channel or forum.

### Automation
Answers and announcements that staff set up once ([guide](guides/automation.md)):
* **Embeds:** Make embeds with a form and a live preview, save them by name and post or reuse them.
* **Autoresponders:** Answer messages that match a text or regex, in the channels and for the roles you choose.
* **Tags:** Saved answers that anyone can post with `/tag`.
* **Feeds:** Post what's new on websites with an RSS or Atom feed, on Bluesky and on Twitch, with a role to ping.

See [Placeholders](placeholders.md) for what you can fill in automatically.

### Role panels
Let members pick their own roles with buttons or a dropdown ([guide](guides/roles.md)):
* **Modes:** One role, a limited number, only adding or only removing, and a role members need first.
* **Checks:** Roles with staff permissions can't be on a panel, and every role is checked again when it's given.

### Engagement
Things for members to do together ([guide](guides/engagement.md)):
* **Counting:** A channel where members count up in turns, with a record and an optional role for whoever ruins it.
* **Suggestions:** Voting buttons on the posts in a forum, and a decision by staff with a reason.
* **Starboard:** A channel with the messages that got the most stars, forum posts included.

### Utility Commands
Streamlined tools to help staff manage and manipulate forum structures on the fly:
* **Mass Recovery:** Quickly restore archived posts back into active rotation.
* **Forum Templates:** Copy existing forum configurations and settings to new channels instantly.
* **Bulk Purge:** Clear all threads in a forum with the option to return thread content to the original authors before deletion.
* **Synchronization:** Tools to ensure all forum threads are correctly indexed and managed by the bot.

---

## Getting Started

1. **Choose what you need:** `/modules list` shows the modules, and `/modules switch` switches them on. You need Manage Server.
2. **Check the permissions:** `/config permissioncheck` shows what the bot still needs, and how to fix it.
3. **Set it up:** with commands (`/help` explains them all) or on the [dashboard](dashboard.md).

Some features have a limit on free servers, or need [Premium](premium.md). What the bot does with your data is in the [privacy policy](privacypolicy.md), and what's new in the [changelog](changelog.md).

---

*Built for communities that value organized discussions.*