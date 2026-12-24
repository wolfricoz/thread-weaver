"""The solved workflow for forum posts (section 02, item 4 of the roadmap; runbook item 02-2).

Who can mark a post solved: its owner (the author, or whoever it was handed over to), staff, and members with the
server's helper role (FORUM_HELPER_ROLE). Who can reopen it: the owner and staff.

Marking solved stores who helped (forum_solve_credits), adds the forum's Solved tag, posts a short closing message
and closes the post after a one-hour grace period (a timed action, so it survives a restart). The post is locked
when it closes only if the forum is set to (forums.lock_on_solve). Reopening removes the tag and the credits,
cancels the close and opens the post again.

Solved posts are skipped by the nudge ladder, SLA alerts and thread keep-alive (forum_threads.solved_at).
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import discord
from discord_py_utilities.messages import send_message

from classes.analytics import Counters
from classes.discordcontrollers.forum.AutoMod import AutoMod
from classes.discordcontrollers.forum.PostThreads import bot_locks, close_post, expect_lock_change, fetch_thread
from classes.kernel import Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.support.PermissionNotice import PermissionNotice
from database.database import ForumThreads
from database.transactions.ForumCreditTransactions import ForumCreditTransactions
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.ForumTransactions import ForumTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.forum import PostCompanion

GRACE = timedelta(hours=1)
CLOSE_KIND = "solved_close"
SOLVED_TAG_NAME = "Solved"
MAX_TAGS = 5  # Discord's limit per post


@dataclass
class Outcome :
	"""What happened, for the reply to whoever marked it: done, and notes for them (missing tag and so on)."""
	done: bool
	notes: list[str] = field(default_factory=list)


def is_staff(member: discord.Member, channel: discord.abc.GuildChannel | discord.Thread | None = None) -> bool :
	"""Pass the post or forum: a staff group can be limited to channels, and counts nowhere without one."""
	return bool(AutoMod().is_staff(member, channel))


def is_helper(member: discord.Member) -> bool :
	role_id = ConfigData().get_key(member.guild.id, ConfigMapping.FORUM_HELPER_ROLE, None)
	if not role_id :
		return False
	return any(str(role.id) == str(role_id) for role in member.roles)


def can_mark(member: discord.Member, post: ForumThreads, thread: discord.Thread | None = None) -> bool :
	return member.id == post.owner_id or is_staff(member, thread) or is_helper(member)


def can_reopen(member: discord.Member, post: ForumThreads, thread: discord.Thread | None = None) -> bool :
	return member.id == post.owner_id or is_staff(member, thread)


def solved_tag(forum: discord.ForumChannel) -> discord.ForumTag | None :
	"""The forum's chosen Solved tag, else a tag named Solved, else None."""
	settings = ForumTransactions().get(forum.id)
	if settings and settings.solved_tag_id :
		tag = forum.get_tag(settings.solved_tag_id)
		if tag :
			return tag
	return discord.utils.find(lambda t : t.name.strip().lower() == SOLVED_TAG_NAME.lower(), forum.available_tags)


async def set_up(forum: discord.ForumChannel, by: discord.abc.User, create: bool,
                 lock: bool | None = None) -> tuple[discord.ForumTag | None, str] :
	"""Saves the forum's Solved tag, making one if it has none and `create` is True, and whether solved posts are
	locked. Returns the tag and why it couldn't be made."""
	tag, problem = solved_tag(forum), ""
	if tag is None and create :
		try :
			tag = await forum.create_tag(name=SOLVED_TAG_NAME, emoji="✅", moderated=True,
			                             reason=f"Solved tag, set up by {by}")
		except discord.Forbidden :
			problem = "I need Manage Channels to create the tag."
		except discord.HTTPException as e :
			problem = f"Discord refused the tag ({e.text})."
	settings = {"solved_tag_id" : tag.id if tag else None}
	if lock is not None :
		settings["lock_on_solve"] = lock
	ForumTransactions().set_settings(forum.id, **settings)
	return tag, problem


def creditable(helpers: list[discord.abc.User], by: discord.abc.User, post: ForumThreads) -> list[discord.abc.User] :
	"""Helpers that can be credited: not bots, not the person marking it, not the post's owner."""
	seen = set()
	result = []
	for helper in helpers :
		if helper.bot or helper.id in (by.id, post.owner_id) or helper.id in seen :
			continue
		seen.add(helper.id)
		result.append(helper)
	return result


async def solve(thread: discord.Thread, post: ForumThreads, by: discord.Member,
                helpers: list[discord.abc.User]) -> Outcome :
	if post.solved_at is not None :
		return Outcome(False, ["This post is already marked solved."])
	outcome = Outcome(True)
	now = datetime.now(timezone.utc)
	ForumThreadTransactions().update(thread.id, solved_at=now, solved_by=by.id, nudge_stage=0, nudged_at=None)
	Counters.bump(thread.guild.id, Counters.Metric.SOLVED_POSTS)
	credited = creditable(helpers, by, post)
	ForumCreditTransactions().add(thread.guild.id, thread.id, [h.id for h in credited], by.id)
	skipped = len(helpers) - len(credited)
	if skipped :
		outcome.notes.append(f"{skipped} pick(s) weren't credited: bots, yourself and the post's author can't be.")

	from classes.discordcontrollers.forum import Nudge  # here, because Nudge imports this module
	if post.nudge_stage >= Nudge.STALE :
		await Nudge.remove_stale_tag(thread)
	await _add_tag(thread, outcome, staff=is_staff(by, thread))

	thanks = f" Thanks to {', '.join(h.mention for h in credited)}!" if credited else ""
	await send_message(thread, f"✅ Marked solved by {by.mention}.{thanks}\n"
	                           f"This post closes in 1 hour. Not solved after all? Press **Reopen**.")
	Scheduler.cancel(thread.guild.id, CLOSE_KIND, target_id=thread.id)
	Scheduler.schedule(thread.guild.id, CLOSE_KIND, now + GRACE, target_id=thread.id)
	await PostCompanion.refresh(thread)
	return outcome


async def reopen(thread: discord.Thread, post: ForumThreads, by: discord.Member) -> Outcome :
	if post.solved_at is None :
		return Outcome(False, ["This post isn't marked solved."])
	ForumThreadTransactions().update(thread.id, solved_at=None, solved_by=None,
	                                 last_activity_at=datetime.now(timezone.utc))
	ForumCreditTransactions().delete_for_thread(thread.id)
	Scheduler.cancel(thread.guild.id, CLOSE_KIND, target_id=thread.id)
	outcome = Outcome(True)
	tag = solved_tag(thread.parent) if isinstance(thread.parent, discord.ForumChannel) else None
	try :
		if tag and any(t.id == tag.id for t in thread.applied_tags) :
			await thread.remove_tags(tag, reason=f"Reopened by {by}")
		if thread.archived or (thread.locked and not post.staff_locked) :
			if thread.locked and not post.staff_locked :
				expect_lock_change(thread)
			await thread.edit(archived=False, locked=bool(post.staff_locked), reason=f"Reopened by {by}")
	except discord.Forbidden :
		bot_locks.discard(thread.id)
		await _missing_permission(thread)
		outcome.notes.append("I couldn't remove the Solved tag or open the post: I need Manage Threads.")
	await send_message(thread, f"🔄 Reopened by {by.mention}.")
	await PostCompanion.refresh(thread)
	return outcome


async def close_after_grace(bot: discord.Client, action: Scheduler.Action) -> None :
	"""The timed action: closes the post an hour after it was marked solved, unless it was reopened since."""
	post = ForumThreadTransactions().get(action.target_id)
	if post is None or post.solved_at is None :
		return
	thread = await fetch_thread(bot, action.target_id)
	if thread is None :
		return
	settings = ForumTransactions().get(post.forum_id)
	lock = bool(settings and settings.lock_on_solve) or bool(post.staff_locked)
	if lock and not thread.locked :
		expect_lock_change(thread)
	try :
		await close_post(thread, "Solved: grace period over", locked=lock)
	except discord.Forbidden :
		bot_locks.discard(thread.id)
		await _missing_permission(thread)


async def _add_tag(thread: discord.Thread, outcome: Outcome, staff: bool) -> None :
	forum = thread.parent
	if not isinstance(forum, discord.ForumChannel) :
		return
	tag = solved_tag(forum)
	if tag is None :
		if staff :
			outcome.notes.append("This forum has no Solved tag. `/forum solved` can create one.")
		return
	if any(t.id == tag.id for t in thread.applied_tags) :
		return
	if len(thread.applied_tags) >= MAX_TAGS :
		outcome.notes.append(f"The post already has {MAX_TAGS} tags, so the Solved tag wasn't added.")
		return
	try :
		await thread.add_tags(tag, reason="Marked solved")
	except discord.Forbidden :
		bot_locks.discard(thread.id)
		await _missing_permission(thread)
		outcome.notes.append("I couldn't add the Solved tag: I need Manage Threads.")


async def _missing_permission(thread: discord.Thread) -> None :
	logging.info(f"Missing Manage Threads for the solved workflow in {thread.guild.id}/{thread.id}")
	await PermissionNotice.notify(thread.guild, channel=thread.parent or thread, missing=["manage_threads"],
	                              purpose="tag, close and reopen solved posts")
