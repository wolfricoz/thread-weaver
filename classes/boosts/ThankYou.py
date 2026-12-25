"""The message that thanks a new booster (section 16, runbook item 16-3). It comes next to Discord's own boost message.

Staff pick a channel with /boost setup, and can write a text, pick a saved embed (06-4), or both. Without a channel
nothing is posted. Besides the shared placeholders there are PLACEHOLDERS.

- Each boost is thanked once: Tracking runs its handlers once per boost. A boost that was already going when the module
  was switched on isn't thanked, and neither is one that only lapsed (it ended less than Perks.GRACE ago).
- Discord doesn't say when a booster adds a second boost, so that one isn't thanked.
- The message pings the booster and nobody else.
"""
import asyncio
import logging
from datetime import datetime, timezone

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation import Embeds
from classes.automation.Actions import typed_reply
from classes.automation.common import Refused
from classes.automation.context import member_context, member_mentions
from classes.boosts import Perks
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import MANAGE_BOOSTS, has_scope
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import boost_channel_gone
from classes.support.PermissionNotice import PermissionNotice, humanize_permission
from classes.templating import fit, render
from database.transactions.BoostTransactions import BoostTransactions
from resources.configs.ConfigMapping import ConfigMapping

# Name -> what it stands for, like MESSAGE_PLACEHOLDERS.
PLACEHOLDERS = {
	"boosts" : "How many boosts the server has",
	"level"  : "The server's boost level",
}
DEFAULT_TEXT = "💜 {user} just boosted **{server}**. Thank you!\n-# Boosts: {boosts} · Level: {level}"
# A setting holds at most 1980 characters.
MAX_TEXT = 1900
# Discord tells about the server's new number of boosts just after the boost itself.
WAIT_SECONDS = 5

# Keeps the waiting tasks alive: asyncio itself only holds weak references.
_waiting: set[asyncio.Task] = set()


# == Settings ==

def channel_id(guild_id: int) -> int | None :
	value = str(ConfigData().get_guild(guild_id).get(ConfigMapping.BOOST_THANKS_CHANNEL) or "")
	return int(value) if value.isdecimal() else None


def text(guild_id: int) -> str | None :
	"""What staff wrote, or None. Read as stored: get_key() would turn a text such as "yes" into True."""
	return ConfigData().get_guild(guild_id).get(ConfigMapping.BOOST_THANKS_TEXT) or None


def embed_id(guild_id: int) -> int | None :
	value = str(ConfigData().get_guild(guild_id).get(ConfigMapping.BOOST_THANKS_EMBED) or "")
	return int(value) if value.isdecimal() else None


Embeds.register_use("boost messages", lambda guild_id, which : ["thank-you"] if embed_id(guild_id) == which else [])


def _missing(channel: discord.abc.GuildChannel, with_embed: bool) -> list[str] :
	return check_missing_channel_permissions(
		channel, ["view_channel", "send_messages", *(["embed_links"] if with_embed else [])])


def check_channel(by: discord.Member, channel: discord.abc.GuildChannel) -> None :
	"""Refuses a channel where the member's staff group doesn't work."""
	if not has_scope(by, MANAGE_BOOSTS, channel) :
		raise Refused(f"You're not allowed to do this in {channel.mention}.")


def set_channel(guild: discord.Guild, channel: discord.abc.GuildChannel | None) -> None :
	"""Picks the channel; None stops the messages. Raises Refused if the bot can't post there."""
	if channel is None :
		ConfigData().remove_key(guild.id, ConfigMapping.BOOST_THANKS_CHANNEL)
		return
	if missing := _missing(channel, embed_id(guild.id) is not None) :
		raise Refused(f"I need {' and '.join(f'**{humanize_permission(p)}**' for p in missing)} in {channel.mention} "
		              f"to post there.")
	ConfigData().add_key(guild.id, ConfigMapping.BOOST_THANKS_CHANNEL, channel.id, overwrite=True)


def set_message(guild: discord.Guild, typed: str, embed_name: str) -> None :
	"""Saves what staff typed in the form. Both empty: back to the default text. Raises Refused."""
	new_text, new_embed = None, None
	if typed.strip() or embed_name.strip() :
		reply = typed_reply(guild, typed, embed_name)
		new_text, new_embed = reply.text, reply.embed_id
	if new_text and len(new_text) > MAX_TEXT :
		raise Refused(f"The text can be at most {MAX_TEXT} characters; this is {len(new_text)}.")
	for key, value in ((ConfigMapping.BOOST_THANKS_TEXT, new_text), (ConfigMapping.BOOST_THANKS_EMBED, new_embed)) :
		if value is None :
			ConfigData().remove_key(guild.id, key)
		else :
			ConfigData().add_key(guild.id, key, value, overwrite=True)


# == Posting ==

def build(member: discord.Member) -> tuple[str | None, discord.Embed | None] :
	"""The message as this member would get it. The default text if nothing is left of what staff made."""
	guild = member.guild
	context = {**member_context(member, guild), "boosts" : guild.premium_subscription_count, "level" : guild.premium_tier}
	which = embed_id(guild.id)
	embed = None if which is None else Embeds.saved_embed(guild.id, which, context)
	filled = fit(render(text(guild.id), context)).strip()
	if not filled and embed is None :
		filled = fit(render(DEFAULT_TEXT, context))
	return filled or None, embed


def on_start(member: discord.Member, new: bool) -> None :
	"""A boost started (Tracking.ON_START)."""
	if not new or channel_id(member.guild.id) is None :
		return
	if BoostTransactions().ended_since(member.guild.id, member.id, datetime.now(timezone.utc) - Perks.GRACE) :
		return

	async def wait() -> None :
		await asyncio.sleep(WAIT_SECONDS)
		Queue().add(_post(member))

	task = asyncio.get_running_loop().create_task(wait())
	_waiting.add(task)
	task.add_done_callback(_waiting.discard)


async def _post(member: discord.Member) -> None :
	guild = member.guild
	where = channel_id(guild.id)
	if where is None :  # switched off in the meantime
		return
	channel = guild.get_channel(where)
	if channel is None :
		logging.info(f"The channel for boost messages in {guild.id} is gone")
		LogRouter.post(guild, LogCategory.BOT_SETTINGS, boost_channel_gone())
		return
	content, embed = build(member)
	if missing := _missing(channel, embed is not None) :
		await PermissionNotice.notify(guild, channel=channel, missing=missing, purpose="thank members who boost")
		return
	await channel.send(content, embed=embed, allowed_mentions=member_mentions(member))
