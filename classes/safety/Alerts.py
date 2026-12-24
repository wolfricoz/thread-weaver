"""Alerts that can't wait: to the staff's alert channel and to the owner by DM.

	Alerts.send(guild, "🚨 **Panic mode is on.** …")                  # returns at once and never raises

- The channel is the setting SAFETY_ALERT_CHANNEL (/safety alerts). Without one, only the owner hears it.
- Through the fastlane, so an alert doesn't wait behind the queue while something is going on.
- Nobody is pinged by it. An alert isn't a log entry: what happened also goes to the moderation log, through LogRouter.
- `view` makes the buttons: a function, because each message needs its own.
"""
import logging
from collections.abc import Callable

import discord

from classes.kernel.Queue import Queue
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Roles import safe_name
from classes.safety import Settings
from classes.templating import fit
from resources.configs.ConfigMapping import ConfigMapping

MakeView = Callable[[], discord.ui.View]


def channel(guild: discord.Guild) -> discord.abc.Messageable | None :
	"""The alert channel, if the server has one that still exists."""
	found = guild.get_channel_or_thread(Settings.number(guild.id, ConfigMapping.SAFETY_ALERT_CHANNEL, 0))
	return found if isinstance(found, discord.abc.Messageable) else None


def send(guild: discord.Guild, text: str, view: MakeView | None = None, *, owner: bool = True) -> None :
	"""Sends the alert. `owner=False`: only to the channel, for news that isn't urgent."""
	Queue().fastlane(_deliver(guild, text, view, owner))


async def _deliver(guild: discord.Guild, text: str, view: MakeView | None, owner: bool) -> None :
	reached = await _to(channel(guild), text, view)
	if owner :
		# A DM doesn't show which server it's about.
		reached = await _to(await owner_of(guild), f"**{safe_name(guild.name)}**\n{text}", view) or reached
	if not reached :
		logging.warning(f"Safety: an alert in {guild.id} reached nobody")


async def owner_of(guild: discord.Guild) -> discord.Member | None :
	"""The server owner, who isn't always in the bot's memory."""
	if guild.owner is not None :
		return guild.owner
	try :
		return await guild.fetch_member(guild.owner_id)
	except DISCORD_ERRORS as e :
		logging.warning(f"Safety: the owner of {guild.id} can't be found: {type(e).__name__}")
		return None


async def _to(target: discord.abc.Messageable | None, text: str, view: MakeView | None) -> bool :
	if target is None :
		return False
	options = {"view" : view()} if view else {}
	try :
		await target.send(fit(text), allowed_mentions=discord.AllowedMentions.none(), **options)
		return True
	except DISCORD_ERRORS as e :
		logging.warning(f"Safety: an alert couldn't be sent to {target.id}: {type(e).__name__}")
		return False
