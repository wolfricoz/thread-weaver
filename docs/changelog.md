---
layout: default
title: Changelog
nav_order: 9
---

# Changelog

A friendly summary of what's changed in Community Weaver. The newest version is at the top.

> This page is maintained by hand. When you ship a new build, add a short, plain-language entry here so server owners
> can see what's new.

## Next release: help forums

**New for everyone**

- **New name.** Forum Manager is now called **Community Weaver**, because it does much more than forums. It is the same bot:
  your settings stay, and you don't have to invite it again.
- **Guided setup.** `/setup` gets the bot running in a few steps: pick *Forum community*, *Safety*, *Everything* or the
  modules you want, and it asks only what each one needs. You see what your choice does before anything is switched on,
  and at the end which permissions the bot still needs. You can also do it on the [dashboard](dashboard.md).
  In a new server, the bot posts a welcome message with buttons that start it.
- **Clearer messages.** Everything the bot says is now in an embed, with a colour for errors, warnings and things that
  worked. Give the bot the *Embed Links* permission; in a channel without it, the text comes without an embed.
- **Guides.** Every module has a [guide](guides.md) that shows how to set it up, with a video.
- **Premium in Discord.** Premium bought in the bot's Discord store counts right away, in all our bots. A premium command on
  a server without premium shows how to get it.
- **Fixed.** Titles of feed posts no longer show backslashes, and a premium command on a server without premium is refused
  once, with the real reason.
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
- **Cases.** `/warn`, `/timeout`, `/kick` and `/note` save a numbered case per server, post it to the moderation log and
  tell the member by DM (not for notes). `/history` shows someone's cases and `/case` looks up, edits and deletes them.
  `/case message` changes the DMs, and `/case require_reason` makes a reason mandatory. Part of the Moderation module.
- **Purge.** `/purge` deletes up to 1,000 messages at once, filtered by member, bots, text, regex, files, links, embeds or
  age. You see how many it is about, with examples, before anything is deleted. Pinned messages always stay. Part of the
  Moderation module.
- **Points and escalation.** Every warning, timeout and kick gives a member points for 30 days. With `/escalation` you
  choose what they're worth, and at how many points someone is timed out or kicked automatically.
- **Member standing.** Staff who can see cases see at a glance how a member is doing: one of seven levels, with everything
  it's based on. It never does anything by itself and isn't stored. `/standing settings` changes what each level takes.
  Members find their own in `/gdpr data`. Part of the Moderation module.
- **Banwatch in member standing.** This isn't available yet. `/standing banwatch` will add how many bans Banwatch knows:
  they lower the level by one step at most.
- **Automod.** `/automod rule add` makes rules that check every new and edited message: words, invites, links, phishing
  links, mass mentions, floods, repeats, capitals, emoji, file types, invisible text, and channels for only media or only
  text. Each rule can log, delete, warn, time out or kick, and can skip roles and channels. `/history` and
  `/automod infractions` show who broke which rule; what they wrote is never stored. This is the new **Automod** module;
  switch it on with `/modules switch`. The checks you set per forum with `/forum` now need this module as well.
- **Spam-bot check.** An automod rule for hacked accounts: whoever posts the same image several times gets a timeout,
  every copy is deleted, and staff get an alert with buttons to undo it or kick.
- **Server logs.** The Logging module (`/modules switch`) posts logs to one channel, or to a channel per kind of log.
  Set it up with `/logging channel`; `/logging ignore` leaves channels, roles, members or bots out.
- **Channel permissions.** `/permissions` copies permissions between channels, syncs channels to their category and
  applies templates: *read-only*, *staff-only*, *hidden* or your own. You see what would change before it happens, and
  `/permissions undo` puts the last change back for up to 7 days. For Administrators, and staff groups the server owner
  allows. This is part of the new **Safety** module; switch it on with `/modules switch`.
- **Anti-nuke.** `/antinuke` stops a staff account or bot that takes the server apart: deleting channels or roles, kicking,
  banning or pruning members, making webhooks, handing out staff permissions or adding bots. Past a limit the bot takes
  their roles and alerts you, with a button to give them back. The server owner switches it on, sets the limits and picks
  who is trusted. Part of the Safety module.
- **Raid detection.** `/raid` notices when many members join, or many messages are posted, within seconds. It locks the
  channels you picked, pauses invites and times out new members who write something, until it's quiet again. Off until you
  switch it on. Part of the Safety module.
- **Panic mode.** `/panic on` makes every channel read-only and pauses invites at once; `/panic off` puts everything back
  exactly as it was. `/safety status` shows what is on and which permissions the bot is missing.
- **Message log.** Deleted and edited messages, with their text if the bot saw them recently. The text is posted in your
  log channel only; the bot doesn't store it.
- **Member log.** Members joining, leaving, being kicked or banned, and changes to nicknames, roles and timeouts. Give the
  bot **View Audit Log** to also see who did it.
- **Moderation and server logs.** Kicks, bans, unbans and prunes, and changes to channels, permissions, roles, threads,
  emoji, webhooks and the server's settings, with who made them. This needs **View Audit Log**. Channels that not everyone
  who reads the log can see are only mentioned, without their name or what changed.
- **Voice log.** Who joins, leaves and moves between voice channels.
- **Your data.** `/gdpr data` sends you a copy of what the bot stores about you, and `/gdpr removal` has it deleted after
  30 days, unless you cancel. Records that servers need for moderation and safety stay until their own time is up:
  warnings and other cases, what automod caught, staff mode requests and who decided on them, who changed permissions or had
  a channel deleted, and roles that anti-nuke took. Both commands say how long.
- **New privacy policy.** The [privacy policy](privacypolicy.md) is rewritten in plain words. It says what the bot stores,
  for how long, and what you can do about it.
- **How long things are kept.** Cases are deleted 3 years after they were opened. What the bot knows about a forum post goes
  180 days after the post is deleted. An AFK status ends after 30 days, and your nickname goes back to what it was. Roles
  that anti-nuke took can be given back for 90 days. Requests to delete data are kept for 2 years after they are finished.
- **Setting changes.** The log of setting changes now also covers channels and roles set with `/config`, and shows
  channels and roles by name.
- **Embeds.** `/embed create` makes an embed with a form and a live preview. Save it by name, post it with `/embed post`,
  or use it in other features. [Placeholders](placeholders.md) such as `{user}` and `{server}` are filled in.
- **Autoresponders.** `/autoresponder add` lets the bot answer messages that contain, equal or start with a text, or match
  a regex, with a text or a saved embed. Limit them to channels and roles. Free servers can have 25; premium has no
  limit. This is part of the new **Automation** module; switch it on with `/modules switch`.
- **Tags.** `/tag` posts an answer that staff saved, as a text or an embed. Staff manage them with `/tags`. This is part of
  the Automation module too.
- **Role panels.** `/rolepanel` makes a message with buttons or a dropdown where members pick their own roles, up to 25 per
  panel. A panel can allow one role, a number of roles, only adding or only removing, and can ask for a role first. Roles
  with staff permissions can't be on a panel. This is the new **Roles** module; switch it on with `/modules switch`.
- **Counting.** `/counting setup` turns a channel into a counting game: members take turns posting the next number. A
  mistake starts over at 1 or is only deleted, and you can give whoever made it a role for 24 hours. `/counting stats`
  shows the record. This is part of the new **Engagement** module; switch it on with `/modules switch`.
- **Suggestions.** `/suggestion setup` picks a forum where every new post gets voting buttons. Staff approve, deny or
  implement a suggestion with a reason; the post gets the matching tag and its author a DM. Part of the Engagement module.
- **Starboard.** `/starboard setup` picks a channel that messages with enough ⭐ are copied to. Forum posts are shown as a
  whole, and a copy goes when its message is deleted. Part of the Engagement module.
- **Look things up.** `/userinfo`, `/serverinfo`, `/avatar` and `/roleinfo` show details that only you see. They are
  part of the new **Utility** module; switch it on with `/modules switch`.
- **Sticky messages.** `/sticky set` keeps a text or a saved embed at the bottom of a text channel. It moves at most once
  every 15 seconds and pings nobody. Free servers can have 3; premium has no limit and can add link buttons. Part of the
  Utility module.
- **Locks.** `/lock` makes a channel, or every channel in a category, read-only until `/unlock` or for a time you pick.
  Unlocking puts the permissions back exactly as they were, and opens channels that were made in a locked category
  meanwhile. Part of the Utility module.
- **Scheduled locks.** `/schedule lock add` locks a channel or category at set hours, on the days you pick, in the server's
  time zone. Free servers can have 3; premium has no limit. Part of the Utility module.
- **AFK.** `/afk` tells people who mention you that you're away. Your next message ends it and lists what you missed.
  The message has to follow the server's automod rules about words, invites and links.
  Staff can show `[AFK]` in nicknames with `/config toggles`. Also part of the Utility module.
- **Boosts.** `/boost setup` gives boosters extra roles, which they keep until 3 days after their boost ends, and thanks
  new boosters in a channel with your own text or a saved embed. This is the new **Boosts** module; switch it on with
  `/modules switch`. To let boosters post what automod stops for others, pick your Server Booster role as an exemption
  in the automod rule.
- **Roles for boosters to pick.** Choose up to 25 roles in `/boost setup`, and each booster can take one of them with
  `/boostrole choose`, swap it or drop it. They lose it 3 days after their boost ends. Part of the Boosts module.
- **Boosters' own role.** An option in `/boost setup` that is off until you switch it on: `/boostrole set` lets a booster
  make a role with their own name, colour and icon (icons need boost level 2). It has no permissions and is deleted 3 days
  after the boost ends. A booster has a role from your list or their own, not both.
- **Weekly digest.** `/digest channel` posts last week's numbers every Monday at 09:00, next to the week before: members,
  messages, forum posts, tickets, cases, automod and boosts. `/digest preview` shows this week so far. Totals only, never names.
  This is the new **Analytics** module; switch it on with `/modules switch`.
- **Feeds.** `/feed add` posts what's new from a website's RSS or Atom feed, a Bluesky profile or a Twitch channel that
  goes live, in a channel you pick. Add your own text and one role to ping; a feed can't ping anyone else. Free servers
  can have 5 feeds, checked every 15 minutes. `/feed test` shows what it looks like, and a feed that stops working is
  paused and reported to staff. YouTube and Twitch only work if whoever runs the bot has set them up. This is the new
  **Feeds** module; switch it on with `/modules switch`.
- **Tickets.** `/ticket panel create` and `/ticket type add` make a message with buttons where members open a ticket: a
  private thread with your staff role, or a post in a forum. A type can ask up to five questions first. Staff can claim a
  ticket; staff and the member can close and reopen it, and it closes by itself after 3 quiet days. The records of
  tickets are deleted 90 days after they close. This is the new **Tickets** module; switch it on with `/modules switch`.
- **Modmail.** With `/modmail setup`, members reach your staff by sending the bot a DM. Staff read it in a private thread
  and answer with `/reply` or the Reply button; anything else they write there is an internal note that the member never
  gets. Replies can be anonymous, and `/modmail block` stops someone from using it. Also part of the Tickets module.
- **Ticket transcripts.** This isn't available yet. When a ticket closes, the bot makes one file of everything that was said,
  with the images. It's off until someone with Manage Server reads and accepts the terms with `/ticket transcripts on`, and
  picks how long they're stored, up to 5 years. They're stored encrypted. The member gets a copy, and the bot can post it in a
  staff channel. Members with Manage Server and the staff of that kind of ticket can read them on the dashboard, delete one or
  only its images with `/ticket transcripts delete`, and, with premium, keep single tickets for up to 10 years with
  `/ticket transcripts mark`. The owner gets a list a month before transcripts expire. When a member asks for their data to
  be deleted, servers can first keep the transcripts they need, with `/ticket transcripts review`.
- **Channel backups.** While the Safety module is on, the bot saves once a day, and whenever anti-nuke steps in, which
  channels there are, with their category, permissions, settings and forum tags. `/snapshot restore`, or the button under an
  anti-nuke alert, makes deleted channels again; existing channels are never changed. Messages can't come back. Backups are
  deleted after 7 days. For Administrators, and staff groups the server owner allows.
- **Staff mode.** Staff work without dangerous permissions, and ask for them with `/staffmode request` when they need them:
  for 15 minutes or 1 hour, or 4 hours if the owner allows it, with a reason. An approver allows it with a button, and
  nobody approves their own request. The bot gives a role and takes it off on time, also after a restart. Whoever deletes
  more than 2 channels, roles and webhooks in 10 minutes loses the role at once, and the channels come back, without their
  messages. `/staffmode protect` picks channels that staff mode can't change or delete. Afterwards your log channel gets a
  summary of what was done. The server owner sets it up with `/staffmode setup`. Part of the Safety module; the bot needs
  **Manage Roles**, **Manage Channels** and **View Audit Log**.
- **Temporary permissions.** `/permissions temporary` gives a member a role, or allows or denies one permission in a channel,
  for 1 hour to 30 days, and takes it back by itself. `/permissions temporary list` shows what is given now.
- **Permission check.** `/config permissioncheck` shows what the bot misses for the modules you switched on, and how to
  fix it: permissions, channels, roles it can't give, and settings that point to something that was deleted. It also lists
  the roles with dangerous permissions and how many members have each; `/antinuke switch` shows those too. Problems in
  channels that you can't see yourself are only counted.
- **Time zone.** `/config timezone` sets the server's time zone, for features that run at a set time. Summer time is
  handled for you.
- **Help.** `/help` shows how to set up the bot and what every command does.
- **New pages.** [All modules](modules.md) shows everything the bot can do, and [Premium](premium.md) what premium adds.
- **Ready for the dashboard.** The bot now lets the dashboard set up every module, with the same rules as the commands
  about who may change what.

**New for premium servers**

- **Permissions in bulk.** `/permissions set` changes permissions on many channels at once, picked by category, type or
  name.
- **Strict staff mode.** With `/staffmode strict`, staff in staff mode can't change or delete channels in Discord. Instead,
  `/staffmode delete` hides a channel and deletes it after 24 hours; until then the owner or an approver can undo it.
- **Reply times.** `/forum sla` tells staff when a post waits too long for a staff reply, with a daily list.
- **Promotion.** `/promote`, or right-click a message and pick *Promote post*, shows a post in another channel or forum.
- **Server networks.** `/network create` links up to 25 servers that you own. Only the home server needs premium.
  `/network rolesync add` lets a role in the home server give a role in another one, and takes it away again when a member
  loses the role or leaves the home server. Members can be asked to verify in the other server first, with
  `/network verified`; roles that make someone staff can't be synced. `/network announce` posts one announcement in every
  server that picked a channel with `/network channel`, after a preview and with other words per server if you like. This
  is the new **Networks** module; switch it on with `/modules switch` in each server. For a shared ban list, use Banwatch.
- **More feeds.** Up to 50 feeds, checked every 5 minutes. Without premium the 5 oldest go on, and the rest wait.

**Fixed**

- **`/cleanup regex` works now.** It never deleted anything before. **If you set it up earlier, it starts now:** messages that
  match your regex and are older than your number of days are deleted, up to 100 per post every hour. Opening messages and
  pinned messages stay. Check it with `/cleanup regex` and choose List, or Remove to stop it.
- `/forum patterns` keeps your regex as you typed it. It used to change it to lower case, which turned `\S` into `\s`.
  Add such patterns again to repair them.
- `/forum recover` opens the archived posts of the forum you pick. It used to skip every forum without "search" in its name.
- Restoring archived posts no longer reopens posts that were closed on purpose.
- The bot no longer keeps asking Discord for a log channel that was deleted.
- The forum automod log no longer pings the people and roles it mentions.
