"""The weekly digest for the dashboard (runbook item 11-3): what `/digest channel` sets, through
classes/analytics/Digest.py. Only the setting; the numbers are posted in Discord."""
import discord

from api.helpers.setup import Body, Id, asks, channel_of, log, setup_router, text_id
from classes.analytics import Digest
from classes.kernel import ServerTime
from classes.kernel.Modules import ANALYTICS
from classes.kernel.StaffScopes import MANAGE_ANALYTICS
from resources.configs.ConfigMapping import ConfigMapping

router = setup_router()


class DigestChannel(Body) :
	"""Where the digest is posted; null to stop it."""
	channel_id: Id | None


def as_data(guild: discord.Guild) -> dict :
	where, due = Digest.channel_id(guild.id), Digest.next_due(guild.id)
	channel = guild.get_channel(where or 0)
	return {"channel_id" : text_id(where), "next" : due.isoformat() if due else None, "timezone" : ServerTime.zone_name(guild.id),
	        # True: everyone on the server can see these numbers, so warn about it.
	        "public"     : channel is not None and Digest.is_public(channel)}


@router.get("/analytics/{guildid}/digest")
async def get_digest(guildid: int, by: discord.Member = asks(ANALYTICS, scope=MANAGE_ANALYTICS)) :
	"""Where the weekly digest is posted, and when the next one comes."""
	return as_data(by.guild)


@router.put("/analytics/{guildid}/digest")
async def set_digest(guildid: int, change: DigestChannel, by: discord.Member = asks(ANALYTICS, scope=MANAGE_ANALYTICS)) :
	"""Picks the channel, or stops the digest."""
	channel, before = channel_of(by.guild, change.channel_id), Digest.channel_id(guildid)
	if channel is not None :
		Digest.check_channel(by, channel)
	Digest.set_channel(guildid, channel)
	if channel is not None or before is not None :
		log(by, ConfigMapping.DIGEST_CHANNEL, channel.mention if channel else None)
	return as_data(by.guild)
