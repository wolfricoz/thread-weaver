"""The developer's channels in the support server.

DEVCHANNEL (#status) is readable by anyone in the support server, so it only gets notices without personal
data: the server count, start-ups. Anything naming a user, a server or its owner goes to AUDIT, a staff-only
channel: server joins and error reports. With AUDIT unset those notices are logged and dropped; they never
fall back to DEVCHANNEL.

bot.get_channel only reads the cache, which can be missing the channel (right after a reconnect, for
instance), so these helpers fall back to the API and never raise.
"""
import logging

import discord

from data.env.loader import env


def _channel_id(key: str) -> int :
	try :
		return int(env(key) or 0)
	except ValueError :
		logging.warning(f"{key} in .env is not a channel id")
		return 0


async def _get_channel(bot, key: str) -> discord.abc.Messageable | None :
	channel_id = _channel_id(key)
	if not channel_id :
		logging.warning(f"{key} channel is not set in .env")
		return None
	channel = bot.get_channel(channel_id)
	if channel is not None :
		return channel
	try :
		return await bot.fetch_channel(channel_id)
	except (discord.HTTPException, discord.InvalidData) as e :
		logging.warning(f"{key} channel {channel_id} is unavailable: {e}")
		return None


async def audit_channel(bot) -> discord.abc.Messageable | None :
	"""The staff-only AUDIT channel, or None if it isn't set or can't be reached."""
	return await _get_channel(bot, "AUDIT")


async def _notify(bot, key: str, text: str, file: discord.File | None = None) -> None :
	try :
		channel = await _get_channel(bot, key)
		if channel is None :
			logging.info(f"{key} notice not delivered: {text}")
			return
		if file is None :
			await channel.send(text)
		else :
			await channel.send(text, file=file)
	except Exception as e :
		logging.warning(f"{key} notice failed ({e}): {text}")


async def notify_dev(bot, text: str) -> None :
	"""Posts a notice in the public DEVCHANNEL (#status). Never put user, server or owner details in it."""
	await _notify(bot, "DEVCHANNEL", text)


async def notify_audit(bot, text: str, file: discord.File | None = None) -> None :
	"""Posts a notice with personal data in the staff-only AUDIT channel. Logged, not raised, on failure."""
	await _notify(bot, "AUDIT", text, file)
