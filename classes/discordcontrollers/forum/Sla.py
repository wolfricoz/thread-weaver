"""Reply-time alerts for forum posts (section 02, roadmap item 6, premium; runbook item 02-9).

Per forum, off by default (/forum sla): how many hours a post may wait for its first staff reply. A post past that
gets one alert in the server's alert channel (FORUM_SLA_CHANNEL). Once a day a digest there lists every open post
that is past its target and still waiting.

Only posts made after the alerts were turned on count, so old posts don't all alert at once. Left alone: posts by
staff, solved posts and posts closed through the bot. Staff means the same as everywhere in the forum features
(Solved.is_staff). Before an alert the post's own history is checked, so a reply the bot missed counts.
"""
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord_py_utilities.messages import send_message

from classes.automation.common import Refused
from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.PostThreads import fetch_thread, track_existing
from classes.kernel import Modules, Scheduler
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from database.database import Forums, ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.ForumTransactions import ForumTransactions
from resources.configs.ConfigMapping import ConfigMapping

DEFAULT_HOURS, MAX_HOURS = 24, 720
DIGEST_KIND = "sla_digest"
DIGEST_HOUR = 8  # UTC
DIGEST_LINES = 20
HISTORY = 100


def switch_on(guild_id: int, forum: discord.ForumChannel, hours: int | None = None,
              channel: discord.TextChannel | None = None) -> tuple[int, int] :
	"""Turns the alerts on for a forum, or changes them. The channel is one for the whole server. Returns the hours and
	the channel's ID; raises Refused without a channel."""
	if channel is not None :
		ConfigData().add_key(guild_id, ConfigMapping.FORUM_SLA_CHANNEL, channel.id, overwrite=True)
	target = ConfigData().get_key(guild_id, ConfigMapping.FORUM_SLA_CHANNEL, None)
	if not target :
		raise Refused("Pick a `channel` for the alerts first.")
	current = ForumTransactions().get(forum.id)
	hours = hours or current.sla_hours or DEFAULT_HOURS
	since = current.sla_since or discord.utils.utcnow()
	ForumTransactions().set_settings(forum.id, sla_hours=hours, sla_since=since)
	return hours, target


def switch_off(forum: discord.ForumChannel) -> None :
	ForumTransactions().set_settings(forum.id, sla_hours=None, sla_since=None)


def register(bot: discord.Client) -> None :
	"""Registers the daily digest; called by the ForumTask cog."""
	Scheduler.register(DIGEST_KIND, lambda action : digest(bot, action))


def on_reply(message: discord.Message, post: ForumThreads) -> None :
	"""A member wrote in a post: notes the first staff reply."""
	if post.first_staff_reply_at is None and message.author.id != post.owner_id \
			and isinstance(message.author, discord.Member) and Solved.is_staff(message.author, message.channel) :
		ForumThreadTransactions().update(post.thread_id, first_staff_reply_at=message.created_at)


def is_late(post: ForumThreads, settings: Forums, now: datetime) -> bool :
	"""Whether the post is past its forum's target without a staff reply."""
	if settings.sla_hours is None or settings.sla_since is None :
		return False
	if post.first_staff_reply_at or post.solved_at or post.closed_at :
		return False
	made = discord.utils.snowflake_time(post.thread_id)  # a thread's id says when it was made
	return made >= settings.sla_since and made <= now - timedelta(hours=settings.sla_hours)


def _by_staff(forum: discord.ForumChannel, post: ForumThreads) -> bool :
	owner = forum.guild.get_member(post.owner_id)
	return owner is not None and Solved.is_staff(owner, forum)


def next_digest(now: datetime) -> datetime :
	today = now.replace(hour=DIGEST_HOUR, minute=0, second=0, microsecond=0)
	return today if today > now else today + timedelta(days=1)


def check_forum(bot: discord.Client, forum: discord.ForumChannel, settings: Forums) -> int :
	"""Queues an alert for each post that just passed the target; called hourly. Returns how many."""
	guild = forum.guild
	if settings.sla_hours is None or not AccessControl().is_premium(guild.id) :
		return 0
	now = datetime.now(timezone.utc)
	if not Scheduler.pending(guild.id, DIGEST_KIND) :
		Scheduler.schedule(guild.id, DIGEST_KIND, next_digest(now))
	posts = ForumThreadTransactions().for_forum(forum.id)
	for thread in forum.threads :  # posts made while the bot was down
		if thread.id not in posts and settings.sla_since and discord.utils.snowflake_time(thread.id) >= settings.sla_since :
			if post := track_existing(thread) :
				posts[thread.id] = post
	late = [post for post in posts.values() if not post.sla_alerted and is_late(post, settings, now)
	        and not _by_staff(forum, post)]
	for post in late :
		Queue().add(alert(bot, guild, post.thread_id), priority=0)
	return len(late)


async def _missed_reply(thread: discord.Thread, post: ForumThreads) -> bool :
	"""Looks for a staff reply the bot didn't see, and stores it."""
	async for message in thread.history(limit=HISTORY, oldest_first=True) :
		if message.author.bot or message.author.id == post.owner_id :
			continue
		author = thread.guild.get_member(message.author.id)
		if author is not None and Solved.is_staff(author, thread) :
			ForumThreadTransactions().update(post.thread_id, first_staff_reply_at=message.created_at)
			return True
	return False


def _channel(guild: discord.Guild) -> discord.TextChannel | None :
	"""Not ConfigData.get_channel(): that reports a missing channel in public, here for every late post each hour."""
	channel_id = ConfigData().get_key(guild.id, ConfigMapping.FORUM_SLA_CHANNEL, None)
	return guild.get_channel(int(channel_id)) if channel_id else None


async def alert(bot: discord.Client, guild: discord.Guild, thread_id: int) -> None :
	"""Posts the one alert for this post, if it's still late by the time the queue gets here."""
	post = ForumThreadTransactions().get(thread_id)
	settings = ForumTransactions().get(post.forum_id) if post else None
	if settings is None or post.sla_alerted or not is_late(post, settings, datetime.now(timezone.utc)) :
		return
	channel = _channel(guild)
	if channel is None :
		logging.info(f"No alert channel for reply times in {guild.id}")
		return
	thread = await fetch_thread(bot, thread_id)
	if thread is None or await _missed_reply(thread, post) :
		return
	await send_message(channel, f"⏰ {_line(thread.name, post)} has waited more than {settings.sla_hours} hours for a "
	                            f"staff reply.")
	ForumThreadTransactions().update(thread_id, sla_alerted=True)


def _line(name: str, post: ForumThreads) -> str :
	title = discord.utils.escape_mentions(discord.utils.escape_markdown(name))
	made = int(discord.utils.snowflake_time(post.thread_id).timestamp())
	return f"<#{post.thread_id}> **{title}** (posted <t:{made}:R>)"


async def digest(bot: discord.Client, action: Scheduler.Action) -> None :
	"""The daily list of late posts that are still open. The hourly check schedules the next one."""
	guild = bot.get_guild(action.guild_id)
	if guild is None or not Modules.is_enabled(guild.id, Modules.FORUMS) or not AccessControl().is_premium(guild.id) :
		return
	now = datetime.now(timezone.utc)
	waiting = []
	for settings in ForumTransactions().get_all(guild.id) :
		forum = guild.get_channel(settings.id)
		if settings.sla_hours is None or forum is None or ConfigData().is_ignored(forum) :
			continue
		for post in ForumThreadTransactions().for_forum(settings.id).values() :
			# Open threads are in the cache; one that isn't was archived or deleted.
			thread = guild.get_thread(post.thread_id)
			if thread is not None and not thread.archived and is_late(post, settings, now) and not _by_staff(forum, post) :
				waiting.append((thread, post))
	channel = _channel(guild) if waiting else None
	if channel is None :
		return
	waiting.sort(key=lambda pair : pair[1].thread_id)  # longest wait first
	lines = [f"- {_line(thread.name, post)}" for thread, post in waiting[:DIGEST_LINES]]
	if len(waiting) > DIGEST_LINES :
		lines.append(f"- and {len(waiting) - DIGEST_LINES} more")
	embed = discord.Embed(title=f"{len(waiting)} post{'s' if len(waiting) != 1 else ''} waiting for a staff reply",
	                      description="\n".join(lines))
	await send_message(channel, embed=embed)
