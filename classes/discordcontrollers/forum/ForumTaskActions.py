import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
from discord.ext import commands
from discord_py_utilities.messages import send_message

from classes.discordcontrollers.forum import RegexCleanup
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.support.ThreadArchive import ThreadArchive
from data.enums.CleanUpTypes import CleanUpTypes
from database.database import ForumCleanup, Forums
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from resources.configs.ConfigMapping import ConfigMapping


MAX_ACTIVE_THREADS = 950  # Discord allows 1,000 per server; the rest is left for new threads


async def reopen_archived(forum: discord.ForumChannel) -> tuple[int, bool] :
	"""Queues the reopening of a forum's archived posts. Returns how many, and whether it stopped because the server
	has too many open threads. Raises what Discord raises when the archived posts can't be read."""
	active_threads: int = len(forum.guild.threads)
	# Posts closed on purpose (solved, by their owner, by a rule) stay closed; only quiet ones are opened again.
	closed = ForumThreadTransactions().closed_ids(forum.id)
	count = 0
	async for thread in forum.archived_threads(limit=None) :
		if not thread.archived or thread.id in closed :
			continue
		if active_threads + count >= MAX_ACTIVE_THREADS :
			logging.info(f"Too many threads in {forum.guild.name}, skipping")
			return count, True
		count += 1
		Queue().add(thread.edit(archived=False))
	return count, False


# This needs to be completely overhauled.

class ForumTask :

	def __init__(self, forum: discord.ForumChannel, config: Forums, bot: commands.Bot) :
		# setting up the data all the underlying functions need to reduce api calls.
		self.forum: discord.ForumChannel = forum
		self.config: Forums = config
		self.enabled_cleanups = [clean.key for clean in self.config.cleanup]
		self.threads: list[discord.Thread] = forum.threads
		self.members: list[int] = [member.id for member in forum.guild.members]
		self.bot = bot
		expected = forum.guild.member_count or 0
		self.members_reliable: bool = bool(self.members) and len(self.members) >= expected * 0.9
		if not self.members_reliable :
			logging.warning(
				f"Member cache for {forum.guild.name} holds {len(self.members)} of {expected} members; "
				f"skipping abandoned-post cleanup to avoid deleting threads from members we cannot see.")


	async def start(self, clean_up_only = False) :
		"""This starts the checking of the forum and will walk through all the tasks."""

		logging.info(f"cleanup starting in {self.forum.name} in {self.forum.guild.name}")
		await self.recover_archived_posts()

		if not ConfigData().get_toggle(self.forum.guild.id, ConfigMapping.CLEANUP_ENABLED, "ENABLED", "ENABLED") :
			logging.info(f"{self.forum.guild.name} does not have cleanup enabled, skipping.")
			return
		for thread in self.threads :
			# We loop through clean_up types, skipping those that aren't configured.
			Queue().add(self.cleanup_forum(thread), priority=0)


	async def recover_archived_posts(self) :
		"""Opens archived posts again, unless the server switched that off."""
		if not ConfigData().get_toggle(self.forum.guild.id, ConfigMapping.RESTORE_ARCHIVED, "ENABLED", "ENABLED"):
			return
		logging.info("recovering archived posts")
		await reopen_archived(self.forum)

	async def cleanup_forum(self, thread: discord.Thread) :
		delete = False
		reason = ""
		if not isinstance(thread, discord.Thread) :
			return

		if CleanUpTypes.ABANDONED in self.enabled_cleanups :
			delete, reason = self.check_user(thread.owner)
		if not delete and CleanUpTypes.OLD in self.enabled_cleanups :
			delete, reason = await self.check_age(thread)
		if not delete and CleanUpTypes.INACTIVITY in self.enabled_cleanups :
			delete, reason = await self.check_inactivity(thread)
		if not delete and CleanUpTypes.REGEX in self.enabled_cleanups :
			# this one just cleans up messages, it doesn't remove the thread.
			await self.check_regex(thread)
		if not delete and CleanUpTypes.MISSING in self.enabled_cleanups :
			delete, reason = await self.check_first_message(thread)
		await self.clean_up_thread(thread, delete, reason)




	# === Cleanup Checks ===


	def check_user(self, member: discord.Member) -> tuple[bool, str] :
		if not self.members_reliable :
			return False, ""
		r = "Deleted abandoned post from user (unable to fetch) because they are no longer in the server."
		if member is None :
			return True, r
		r = f"Deleted abandoned post from {member.name} because they are no longer in the server."
		if member.id not in self.members :
			return True, r
		return False, ""

	async def check_age(self, thread: discord.Thread):
		conf = self.fetch_cleanup_data(CleanUpTypes.OLD)
		if not conf.days or conf.days < 1:
			logging.warning(f"Failed to find days")
			return False, ""
		async for message in thread.history(limit=1, oldest_first=True):
			if message.created_at.astimezone(timezone.utc) < datetime.now(timezone.utc) - timedelta(days=conf.days):
				return True, f"`{thread.name}` has been automatically removed because it exceeded the {conf.days}-day age limit."


		return False, ""

	async def check_regex(self, thread: discord.Thread) -> None :
		"""Deletes messages that match the forum's regex and are older than its number of days. The post itself stays."""
		for conf in self.fetch_cleanup_data(CleanUpTypes.REGEX) or [] :
			if not conf.extra or not conf.days or conf.days < 1 :
				logging.warning(f"The regex clean-up of forum {self.forum.name} has no pattern or no number of days")
				continue
			await RegexCleanup.clean(thread, [conf.extra], conf.days)


	async def check_first_message(self, thread: discord.Thread) -> tuple[bool, str] :
		try:
			message = await thread.fetch_message(thread.id)
		except discord.NotFound:
			return True, f"`{thread.name}` has been automatically removed because the main message was missing."
		except Exception as e:
			return False, ""
		return False, ""


	async def check_inactivity(self, thread: discord.Thread) -> tuple[bool, str] :
		"""
		Checks the most recent message in the thread, if it passes the time limit the thread is removed.

		"""
		conf = self.fetch_cleanup_data(CleanUpTypes.INACTIVITY)
		if not conf.days or conf.days < 1:
			logging.warning(f"Failed to find days")
			return False, ""



		async for message in thread.history(limit=1, oldest_first=False):
			if message.created_at.astimezone(timezone.utc) < datetime.now(timezone.utc) - timedelta(days=conf.days):
				return True, f"`{thread.name}` has been automatically removed because it exceeded the {conf.days}-day inactivity limit."
		return False, ""




	# === Support functions ===

	def fetch_cleanup_data(self, type: str) -> ForumCleanup | list[Any] | None :
		regex = []
		for c in self.config.cleanup:
			if c.key == type and type != CleanUpTypes.REGEX:
				return c
			if c.key == type and type == CleanUpTypes.REGEX:
				regex.append(c)
		if len(regex) >= 1 :
			return regex

		return None

	async def clean_up_thread(self, thread: discord.Thread, delete, reason):
		file_name = f"{thread.guild.name}_{thread.name}"
		if not delete:
			return
		channel = await ConfigData().get_channel(thread.guild, ConfigMapping.CLEANUP_LOG, optional=True)
		if isinstance(channel, discord.TextChannel) :
			archiver = ThreadArchive(file_name, thread)
			await archiver.run()
			await send_message(channel, f"[Automated Cleanup] `{thread.name}` has been automatically removed: {reason}", files=[discord.File(fp=archiver.zip_path, filename=file_name)])
			await archiver.clean_up()
		Queue().add(thread.delete(reason=reason), 0)
		if thread.owner in thread.guild.members:
			Queue().add(send_message(thread.owner, f"[Automated Cleanup] `{thread.name}` has been automatically removed: {reason}"))






