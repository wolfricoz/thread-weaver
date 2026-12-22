"""The DM a member gets when they are warned, timed out or kicked (section 03, runbook item 03-2).

On by default per action; staff can switch one off or change its text with /case message. Notes are never sent. The
texts take the shared placeholders plus {reason} and, for a timeout, {duration} and {until}.
"""
import asyncio
import logging
from datetime import datetime, timedelta
from enum import StrEnum

import discord
from discord.utils import escape_mentions

from classes.automation.context import member_context
from classes.kernel.ConfigData import ConfigData
from classes.support import Durations
from classes.templating import fit, render
from data.enums.Cases import CaseType
from resources.configs.ConfigMapping import ConfigMapping

# What can go wrong between the bot and Discord, besides a bug.
DISCORD_ERRORS = (discord.HTTPException, OSError, asyncio.TimeoutError)
MAX_TEXT = 1500

SWITCHES = {
	CaseType.WARN    : ConfigMapping.CASE_DM_WARN,
	CaseType.TIMEOUT : ConfigMapping.CASE_DM_TIMEOUT,
	CaseType.KICK    : ConfigMapping.CASE_DM_KICK,
}
TEXTS = {
	CaseType.WARN    : ConfigMapping.CASE_DM_WARN_TEXT,
	CaseType.TIMEOUT : ConfigMapping.CASE_DM_TIMEOUT_TEXT,
	CaseType.KICK    : ConfigMapping.CASE_DM_KICK_TEXT,
}
DEFAULT_TEXTS = {
	CaseType.WARN    : "You got a warning in **{server}**.\nReason: {reason}",
	CaseType.TIMEOUT : "You were timed out in **{server}** for {duration}, until {until}.\nReason: {reason}",
	CaseType.KICK    : "You were kicked from **{server}**.\nReason: {reason}",
}


class DmStatus(StrEnum) :
	"""What happened to the DM about a case."""
	SENT = "sent"
	FAILED = "failed"  # closed DMs, or they blocked the bot
	OFF = "off"  # the server doesn't send this one


def is_on(guild_id: int, kind: CaseType) -> bool :
	return kind in SWITCHES and ConfigData().get_toggle(guild_id, SWITCHES[kind], default="ENABLED")


def template(guild_id: int, kind: CaseType) -> str :
	# Read as stored: get_key() would turn a text such as "no" into False.
	return str(ConfigData().get_guild(guild_id).get(TEXTS[kind]) or DEFAULT_TEXTS[kind])


def build(guild: discord.Guild, kind: CaseType, user: discord.abc.User, reason: str | None,
          duration: timedelta | None = None, until: datetime | None = None) -> str :
	"""The text of the DM."""
	context = {**member_context(user, guild), "reason" : escape_mentions(reason or "no reason given")}
	if kind == CaseType.TIMEOUT :
		context |= {"duration" : Durations.describe(duration), "until" : discord.utils.format_dt(until, "f")}
	return fit(render(template(guild.id, kind), context))


async def send(guild: discord.Guild, kind: CaseType, user: discord.abc.User, reason: str | None,
               duration: timedelta | None = None,
               until: datetime | None = None) -> tuple[DmStatus, discord.Message | None] :
	"""Sends the DM, if the server wants it. Never raises: a DM that fails must not stop the punishment."""
	try :
		if not is_on(guild.id, kind) :
			return DmStatus.OFF, None
		if user.bot :
			return DmStatus.FAILED, None
		text = build(guild, kind, user, reason, duration, until)
		return DmStatus.SENT, await user.send(text, allowed_mentions=discord.AllowedMentions.none())
	except DISCORD_ERRORS as e :
		logging.info(f"Could not DM {user.id} about a {kind} in {guild.id}: {type(e).__name__}")
	except Exception as e :
		logging.error(f"The DM to {user.id} about a {kind} in {guild.id} failed: {type(e).__name__}", exc_info=True)
	return DmStatus.FAILED, None


async def withdraw(message: discord.Message | None) -> None :
	"""Deletes a DM about something that didn't happen after all."""
	if message is None :
		return
	try :
		await message.delete()
	except DISCORD_ERRORS as e :
		logging.warning(f"Could not take back a DM: {type(e).__name__}")
