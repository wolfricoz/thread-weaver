"""What the dashboard routes do inside the bot, kept apart from the routes so later items can replace the parts
AgeVerifier has and this bot doesn't have yet:

- `queue_permission_check()` posts the permission check in Discord (classes/configsetup.py, item 11-2).
- `start_auto_setup()` becomes the guided setup in item 11-4. Until then it refuses: nothing is set up.
- `queue_change_log()` moves to the bot-settings log in item 04-6.
"""
import discord
from discord.ext import commands
from fastapi import HTTPException, Request

from classes import configsetup
from classes.kernel.Queue import Queue
from classes.kernel.config.utils import ConfigUtils


def find_guild(request: Request, guild_id: int) -> discord.Guild | None :
	"""The server from the bot's cache; only the cached one has the channels, roles and member data."""
	bot: commands.Bot = request.app.state.bot
	return bot.get_guild(guild_id)


def require_guild_data(guild: discord.Guild) -> None :
	"""During a Discord outage the cached server can be unavailable: no name, no members and no guild.me."""
	if guild.unavailable or guild.me is None :
		raise HTTPException(status_code=503,
		                    detail="Discord hasn't sent this server's data yet, please try again in a few minutes")


def queue_permission_check(guild: discord.Guild) -> str :
	"""Queues the check that posts in Discord, and returns what the dashboard may say about it."""
	Queue().add(configsetup.check_and_report(guild), priority=2)
	return f"Permission check for {guild.name} queued. It is posted in the moderation log, or sent to the server owner"


def start_auto_setup(guild: discord.Guild) -> dict :
	"""Refuses with 501, so the dashboard never reports a setup that didn't start (item 11-4)."""
	raise HTTPException(status_code=501, detail="Automatic setup isn't available for this bot yet. Nothing was changed")


def queue_change_log(guild: discord.Guild, changes: dict, user_name: str) -> None :
	"""Queues the config change log. Names and values come from the website, so they must not ping anyone or break
	out of the log's code block."""
	name = discord.utils.escape_mentions(discord.utils.escape_markdown(" ".join(user_name.split())[:100]))
	Queue().add(ConfigUtils.log_change(guild, {_plain(key) : _plain(value) for key, value in changes.items()}, name),
	            priority=0)


def _plain(value) -> str | None :
	"""A key or value as harmless text. None stays None, which the log shows as a removed key."""
	return None if value is None else discord.utils.escape_mentions(str(value).replace("`", "'"))
