# Module tests and videos

Live tests of every Forum Manager module on the Discord Manager Test Server, 26 December 2026. They were done with one
test account (Admin role, not the server owner), on a server without premium. Each module has one video, which is also in its [guide](../guides.md). All replies of the bot are embeds since then; the videos were recorded again to show that. Setting things
up (making a rule, a panel or a feed) was tested in the first round and isn't in every video.

**Passed** covers only what is listed. Anything that needs a second person was skipped.

| Module | Video | Passed | Skipped: needs a second person | Skipped: other reasons |
|---|---|---|---|---|
| Core | [core.gif](core.gif) | Setup, `/modules list`, `/config permissioncheck`; owner-only questions are refused | | |
| Forums | [forums.gif](forums.gif) | Solved, tag, companion buttons, renaming a post | Hand over, crediting a helper | Not tried: close, reopen, reminders, templates, tag rules, clean-up. Premium features |
| Automod | [automod.gif](automod.gif) | Making, listing and opening a rule; staff are left alone | A rule removing a member's message | |
| Moderation | [moderation.gif](moderation.gif) | `/history`, `/escalation add` and `list`, `/purge` with its log | `/warn`, `/timeout`, `/kick`, `/note`, cases, an escalation step going off | |
| Safety | [safety.gif](safety.gif) | `/safety status`, `/panic on` and `off` (29 of 29 channels each way) | Raid detection, staff mode approval | Owner only: alerts, anti-nuke, limits, staff mode setup |
| Logging | [logging.gif](logging.gif) | Edits, deletes, bulk deletes, settings changes, mod log, all as embeds | | Many entries at once sharing an embed: automated tests only |
| Tickets | [tickets.gif](tickets.gif) | Making and posting a panel, opening a ticket, closing it with a reason | Staff handling someone else's ticket | Not tried: claim, modmail |
| Automation | [automation.gif](automation.gif) | Tag, autoresponder | | |
| Roles | [roles.gif](roles.gif) | Making and posting a role panel, picking a role | | |
| Engagement | [engagement.gif](engagement.gif) | Counting (also refuses the same person twice) and its stats, suggestions up to approval | Continuing the count, starboard | |
| Utility | [utility.gif](utility.gif) | `/userinfo`, sticky message, `/lock`, `/unlock` | AFK reply | |
| Boosts | [boosts.gif](boosts.gif) | Setup, preview of the thank-you message | | Needs a real boost: giving and taking away the roles |
| Analytics | [analytics.gif](analytics.gif) | Digest channel, preview with the right numbers | | The weekly post itself: first one due 28 December |
| Feeds | [feeds.gif](feeds.gif) | Adding an RSS feed, `/feed test` | | Not tried: other sources, a new item arriving by itself |
| Networks | [networks.gif](networks.gif) | Only `/network info` and the premium refusal | | Needs premium, the server owner and a second server |

## Problems found

1. **Feeds (fixed):** a hyphen in a title showed as `\-`, for example `Pgpool\-II 4.8.0 released.` Discord doesn't remove the
   backslashes in the text of a link, so the title is now the embed's own title.
2. **Premium commands (fixed):** the refusal was sent twice: "This command is premium only", then "You do not have
   permission." Now it's one message: "This command is only for premium servers."
3. **Pings (fixed):** a message that starts with a line of pings, such as a new ticket, showed that line above the embed and in
   it. Now it's only above the embed.
