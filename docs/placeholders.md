---
layout: default
title: Placeholders
nav_order: 3
---

# Placeholders

You can write these in saved embeds (`/embed`), autoresponders (`/autoresponder`), tags (`/tags`) and the
thank-you message for boosters (`/boost setup`). The bot replaces them when it posts the message.

| Placeholder | What it becomes |
|-------------|-----------------|
| `{user}` | The member, as a mention |
| `{user_name}` | The member's username |
| `{user_id}` | The member's Discord ID |
| `{server}` | The server's name |
| `{member_count}` | How many members the server has |
| `{ticket}` | The ticket's number (only in the first message of a ticket) |

Only in the thank-you message for boosters:

| Placeholder | What it becomes |
|-------------|-----------------|
| `{boosts}` | How many boosts the server has |
| `{level}` | The server's boost level |

The text of a feed (`/feed add`) only has `{server}`, `{member_count}` and these:

| Placeholder | What it becomes |
|-------------|-----------------|
| `{title}` | The title of the video, stream, post or article |
| `{link}` | Its link |
| `{author}` | Who made it |

With `{link}` in the text, Discord shows its own preview of the page instead of the bot's card.

The member is:

- in an autoresponder: whoever wrote the message that is answered;
- in a tag: whoever used `/tag`;
- in the thank-you message: the booster;
- in an embed posted with `/embed post`: whoever posted it.

Good to know:

- `{user}` in a text pings that member. In an embed it shows the name, but Discord doesn't ping anyone. The bot's answers
  never ping anyone else, also not when the text has another mention or `@everyone` in it.
- Anything else between braces stays as you typed it.
- Links in an embed (images) are used as they are, without placeholders.
- If a filled-in text gets longer than Discord allows, it is cut off at the end.
