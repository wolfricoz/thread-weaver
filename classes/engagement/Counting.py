"""Counting channels: members count up together, one number at a time (section 08, runbook item 08-1).

- The next number, by someone else than the last one: ✅, and the count goes up.
- A wrong number: ❌, back to 0 and an announcement. A channel can also only delete wrong numbers.
- The same person twice in a row: deleted, and nothing changes, whatever the number was.
- Whoever ruins the count can get a role for 24 hours. A timed action takes it off, also after a restart, and also when
  the module is switched off or the channel stopped counting.
- When the latest number is edited or deleted, the bot posts it again, so everyone can see where the count is.

Messages that aren't a whole number are left alone, so members can talk. A wrong number while the count is at 0 has
nothing to ruin: it only gets a ❌.

A number is judged and saved in one database transaction that locks the channel's row (CountingTransactions.count), so
two numbers at the same moment can't both count. What the bot does on Discord follows through the queue, in order.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

import discord

from classes.kernel import Modules, Scheduler
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import role_not_given, temporary_role_stuck
from classes.permissions.Roles import cannot_give, safe_name
from classes.roles.RolePicks import panel_problem
from classes.support.PermissionNotice import PermissionNotice
from database.transactions.CountingTransactions import Count, CountingTransactions, DELETE_ONLY, Outcome, RESET

MODES = {RESET : "Start again at 1", DELETE_ONLY : "Only delete the wrong number"}
# What the bot needs in a counting channel.
PERMISSIONS = ["view_channel", "send_messages", "add_reactions", "read_message_history", "manage_messages"]
NUMBER = re.compile(r"[0-9]+")
MAX_NUMBER = 10 ** 15

RUINED_FOR = timedelta(hours=24)
RUINED_KIND = "counting_ruined"
# When the role can't be taken off, the bot tries again every hour, for a week at most.
RETRY, MAX_TRIES = timedelta(hours=1), 168

SILENT = discord.AllowedMentions.none()

# The ids of all counting channels, because every message is checked against them. None until first used.
_channels: set[int] | None = None


def channels() -> set[int] :
	global _channels
	if _channels is None :
		_channels = set(CountingTransactions().ids())
	return _channels


def forget() -> None :
	"""Reads the counting channels from the database again the next time. Call it after adding or removing one."""
	global _channels
	_channels = None


def read_number(text: str) -> int | None :
	"""The whole number a message consists of, or None. Only the digits 0 to 9: int() also takes other scripts."""
	text = text.strip()
	if not NUMBER.fullmatch(text) :
		return None
	# A number longer than any count is just wrong; reading thousands of digits is wasted work.
	return int(text) if len(text) <= 30 else MAX_NUMBER * 10


def on_message(message: discord.Message) -> None :
	"""Judges a member's message. Called for every message, so the database is only asked in a counting channel."""
	if message.channel.id not in channels() or not Modules.is_enabled(message.guild.id, Modules.ENGAGEMENT) :
		return
	number = read_number(message.content)
	if number is None :
		return
	count = CountingTransactions().count(message.channel.id, number, message.author.id, message.id)
	if count is None :
		forget()
	elif count.outcome == Outcome.RIGHT :
		Queue().add(_react(message, "✅"))
	elif count.outcome == Outcome.RUINED :
		Queue().add(_ruined(message, count))
	else :  # ahead of the reactions: a wrong number that stays visible for long makes the next member miscount
		Queue().add(_delete(message), priority=2)


async def _react(message: discord.Message, emoji: str) -> None :
	try :
		await message.add_reaction(emoji)
	except discord.NotFound :
		pass  # deleted in the meantime
	except discord.Forbidden as e :
		if e.code != 90001 :  # the member blocked the bot, which staff can't fix
			await PermissionNotice.notify(message.guild, channel=message.channel,
			                              missing=["add_reactions", "read_message_history"], purpose="check the count")


async def _delete(message: discord.Message) -> None :
	try :
		await message.delete()
	except discord.NotFound :
		pass
	except discord.Forbidden :
		await PermissionNotice.notify(message.guild, channel=message.channel, missing=["manage_messages"],
		                              purpose="delete numbers that don't count")


async def _ruined(message: discord.Message, count: Count) -> None :
	await _react(message, "❌")
	if count.before == 0 :
		return
	try :
		await message.channel.send(
			f"❌ {message.author.mention} ruined the count at **{count.before}**: the next number was {count.before + 1}. "
			f"Start again at **1**.\n-# High score: {count.high_score}", allowed_mentions=SILENT)
	except discord.Forbidden :
		await PermissionNotice.notify(message.guild, channel=message.channel, missing=["send_messages"],
		                              purpose="say that the count starts again")
	if count.ruined_role_id :
		await _give_role(message.author, count.ruined_role_id)


# == The latest number was edited or deleted ==

def on_deleted(guild: discord.Guild, channel_id: int, message_ids: set[int]) -> None :
	row = _row(guild, channel_id)
	if row is not None and row.last_message_id in message_ids :
		Queue().add(_repost(guild, channel_id, row.last_message_id))


def on_edited(guild: discord.Guild, message: discord.Message) -> None :
	row = _row(guild, message.channel.id)
	if row is not None and row.last_message_id == message.id and message.author.id != guild.me.id \
			and read_number(message.content) != row.current :
		Queue().add(_repost(guild, message.channel.id, message.id))


def _row(guild: discord.Guild, channel_id: int) :
	if channel_id not in channels() or not Modules.is_enabled(guild.id, Modules.ENGAGEMENT) :
		return None
	return CountingTransactions().get(channel_id)


async def _repost(guild: discord.Guild, channel_id: int, gone_id: int) -> None :
	"""Posts the latest number again, unless the count went on since."""
	row, channel = CountingTransactions().get(channel_id), guild.get_channel(channel_id)
	if row is None or channel is None or row.last_message_id != gone_id :
		return
	counter = guild.get_member(row.last_counter_id) if row.last_counter_id else None
	name = safe_name(counter.display_name) if counter else "Someone"
	try :
		posted = await channel.send(f"{name}: {row.current}", allowed_mentions=SILENT)
	except discord.Forbidden :
		await PermissionNotice.notify(guild, channel=channel, missing=["send_messages"], purpose="keep the count readable")
		return
	CountingTransactions().move_last_message(channel_id, gone_id, posted.id)


# == The "ruined it" role ==

def role_refusal(by: discord.Member, role: discord.Role) -> str | None :
	"""Why this member can't pick the role, or None. It has to be one they could give themselves, without staff powers."""
	if by.id != by.guild.owner_id and role >= by.top_role :
		return f"**{safe_name(role.name)}** is not below your highest role."
	return panel_problem(role)


def _pending(guild_id: int, member_id: int, role_id: int) -> list[Scheduler.Action] :
	return [action for action in Scheduler.pending(guild_id, RUINED_KIND, member_id) if action.details.get("role") == role_id]


async def _give_role(member: discord.Member, role_id: int) -> None :
	"""Gives the role for 24 hours. The end is planned first, so a restart in between can't make it permanent."""
	guild = member.guild
	role = guild.get_role(role_id)
	why = "The role for whoever ruins the count was deleted." if role is None else panel_problem(role)
	if why :
		LogRouter.post(guild, LogCategory.BOT_SETTINGS, role_not_given(member, f"{why} Change it with `/counting settings`."))
		return
	planned = _pending(guild.id, member.id, role_id)
	if member.get_role(role_id) and not planned :
		return  # someone gave it to them by hand, so it isn't the bot's to take off
	Scheduler.schedule(guild.id, RUINED_KIND, datetime.now(timezone.utc) + RUINED_FOR, target_id=member.id,
	                   details={"role" : role_id})
	for action in planned :  # the 24 hours start over
		Scheduler.cancel_id(action.id)
	try :
		await member.add_roles(role, reason="Ruined the count")
	except discord.HTTPException as e :
		# The planned end stays: Discord may have given the role and only failed to say so.
		logging.info(f"Counting: role {role_id} not given in {guild.id}: {e.status}")
		if isinstance(e, discord.Forbidden) :
			LogRouter.post(guild, LogCategory.BOT_SETTINGS, role_not_given(member, "Discord didn't let me give it."))


async def end_role(bot: discord.Client, action: Scheduler.Action) -> None :
	"""The timed action: takes the role off, whatever the settings are now."""
	guild = bot.get_guild(action.guild_id)
	role = guild.get_role(action.details["role"]) if guild else None
	if role is None :
		return
	why = cannot_give(role)
	if why is None :
		try :
			member = guild.get_member(action.target_id) or await guild.fetch_member(action.target_id)
			await member.remove_roles(role, reason="Ruined the count: the 24 hours are over")
			return
		except discord.NotFound :
			return  # they left
		except discord.HTTPException as e :
			why = f"Discord answered with error {e.status}."
	tries = action.details.get("tries", 0) + 1
	if tries == 1 :
		LogRouter.post(guild, LogCategory.BOT_SETTINGS, temporary_role_stuck(action.target_id, why))
	if tries < MAX_TRIES :
		Scheduler.schedule(guild.id, RUINED_KIND, datetime.now(timezone.utc) + RETRY, target_id=action.target_id,
		                   details={**action.details, "tries" : tries})
