"""Erasing a member's data on request, as AgeVerifier does it: 30 days after asking, unless they cancel.

request() and cancel() are what the buttons in views/buttons/GdprRemoval.py call. purge_due() runs daily
(tasks/ServerTasks.py). What is erased comes from classes/gdpr/Registry.py; Sources is imported here so that nothing
can run before everything is registered.

The bot keeps working for the member until the day itself, and stores new things if they go on using it; the removal
covers those too.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import discord

from classes.gdpr import Registry, Sources  # noqa: F401
from classes.gdpr.Registry import Section
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from database.transactions.GdprTransactions import GdprTransactions

GRACE_DAYS = 30


def format_date(when: datetime) -> str :
	return f"{discord.utils.format_dt(when, 'F')} ({discord.utils.format_dt(when, 'R')})"


def pending(user_id: int) -> str | None :
	"""The date of the member's open request, for a message, or None."""
	row = GdprTransactions().pending(user_id)
	return format_date(row.purge_at) if row else None


async def request(bot: discord.Client, user: discord.abc.User) -> str :
	"""Plans the removal and tells the servers it's about. Returns the date for a message. Raises if it isn't saved."""
	row = GdprTransactions().add(user.id, datetime.now(timezone.utc) + timedelta(days=GRACE_DAYS))
	when = format_date(row.purge_at)
	logging.info(f"GDPR: removal {row.id} planned for {row.purge_at:%Y-%m-%d}")
	for guild, titles in _servers(bot, user, await asyncio.to_thread(Registry.collect, user.id)) :
		LogRouter.post(guild, LogCategory.MODERATION, entries.data_removal(user, titles, when))
	return when


async def cancel(bot: discord.Client, user: discord.abc.User) -> bool :
	"""Cancels the open request. False if there was none (or it was carried out in the meantime)."""
	if not GdprTransactions().cancel(user.id) :
		return False
	for guild, _ in _servers(bot, user, await asyncio.to_thread(Registry.collect, user.id)) :
		LogRouter.post(guild, LogCategory.MODERATION, entries.data_removal_cancelled(user))
	return True


def _servers(bot: discord.Client, user: discord.abc.User, sections: list[Section]) -> list[tuple[discord.Guild, list[str]]] :
	"""The servers that lose something, with what. As in AgeVerifier, only those the member is still in."""
	titles: dict[int, list[str]] = {}
	for section in sections :
		for server_id in dict.fromkeys(record.server_id for record in section.erasable if record.server_id) :
			titles.setdefault(server_id, []).append(section.source.title.lower())
	guilds = [(bot.get_guild(server_id), found) for server_id, found in titles.items()]
	return [(guild, found) for guild, found in guilds if guild is not None and guild.get_member(user.id) is not None]


async def purge_due(now: datetime | None = None) -> int :
	"""Erases the data of everyone whose date has come. A removal that fails in part is tried again the next day.
	Returns how many are done."""
	done = 0
	for row in GdprTransactions().due(now or datetime.now(timezone.utc)) :
		await asyncio.sleep(0)
		if not GdprTransactions().is_open(row.id) :  # cancelled a moment ago
			continue
		failed = Registry.erase(row.user_id)
		if failed :
			logging.error(f"GDPR: removal {row.id} isn't finished, trying again tomorrow. Failed: {', '.join(failed)}")
			continue
		GdprTransactions().mark_done(row.id)
		done += 1
	if done :
		logging.info(f"GDPR: carried out {done} removals")
	return done
