"""OP self-service for forum posts (section 02, roadmap item 3; runbook item 02-4).

The post's owner (its author, or whoever it was handed over to) and staff can rename, close, reopen and hand over
a post; nobody else can. Discord can't change a thread's real owner, so a handover changes the owner the bot
tracks (forum_threads.owner_id), which every forum feature uses.

Locking stays staff-only. A staff lock (from /post lock, or a lock set by hand in Discord) is stored as
forum_threads.staff_locked, and the owner can't reopen a staff-locked post. Locks the bot sets itself (a solved
post closing in a forum set to lock) are not staff locks: PostThreads.expect_lock_change() marks them first, so the
thread-update listener can tell them apart.
"""
import time
from collections.abc import Awaitable
from dataclasses import dataclass

import discord
from discord_py_utilities.messages import send_message

from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.PostThreads import bot_locks, close_post, expect_lock_change
from database.database import ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from views.forum import PostCompanion

MAX_TITLE = 100  # Discord's limit for a thread name
# Discord allows two renames per thread per 10 minutes. discord.py would silently wait out that limit, holding up
# every other edit of the post (closing it, for one), so a third rename is refused instead.
RENAME_LIMIT = 2
RENAME_WINDOW = 600
_renames: dict[int, list[float]] = {}


@dataclass(frozen=True)
class Result :
	ok: bool
	message: str


def can_control(member: discord.Member, post: ForumThreads, thread: discord.Thread | None = None) -> bool :
	return member.id == post.owner_id or Solved.is_staff(member, thread)


def _refused(action: str) -> Result :
	return Result(False, f"Only the post's owner and staff can {action} it.")


async def _edit(thread: discord.Thread, **changes) -> Result | None :
	"""Edits the thread; returns a failed Result if Discord refuses, None when it worked."""
	return await _attempt(thread, thread.edit(**changes))


async def _attempt(thread: discord.Thread, change: Awaitable) -> Result | None :
	try :
		await change
	except discord.Forbidden :
		await Solved._missing_permission(thread)
		return Result(False, "I need Manage Threads to do that.")
	except discord.HTTPException as e :
		return Result(False, f"Discord refused: {e.text or e}")
	return None


async def rename(thread: discord.Thread, post: ForumThreads, by: discord.Member, title: str) -> Result :
	if not can_control(by, post, thread) :
		return _refused("rename")
	title = " ".join(title.split())
	if not title or len(title) > MAX_TITLE :
		return Result(False, f"A title needs 1 to {MAX_TITLE} characters.")
	now = time.monotonic()
	recent = [at for at in _renames.get(thread.id, []) if now - at < RENAME_WINDOW]
	if len(recent) >= RENAME_LIMIT :
		return Result(False, "Discord allows two renames per 10 minutes for a post. Please try again later.")
	for old in [key for key, times in _renames.items() if now - times[-1] >= RENAME_WINDOW] :
		del _renames[old]
	_renames[thread.id] = [*recent, now]
	failed = await _edit(thread, name=title, reason=f"Renamed by {by}")
	return failed or Result(True, f"Renamed to **{discord.utils.escape_markdown(title)}**.")


async def close(thread: discord.Thread, post: ForumThreads, by: discord.Member) -> Result :
	if not can_control(by, post, thread) :
		return _refused("close")
	if thread.archived :
		return Result(False, "This post is already closed.")
	await send_message(thread, f"🔒 Closed by {by.mention}.")
	failed = await _attempt(thread, close_post(thread, f"Closed by {by}"))
	return failed or Result(True, "Closed.")


async def reopen(thread: discord.Thread, post: ForumThreads, by: discord.Member) -> Result :
	if not can_control(by, post, thread) :
		return _refused("reopen")
	staff = Solved.is_staff(by, thread)
	if post.staff_locked and not staff :
		return Result(False, "Staff locked this post, so only staff can reopen it.")
	if thread.archived and post.form_filled is False and not staff :
		return Result(False, "Press **Fill in the form** on my first message in this post; that opens it again.")
	if post.solved_at is not None :
		outcome = await Solved.reopen(thread, post, by)
		return Result(outcome.done, "\n".join(["Reopened." if outcome.done else "", *outcome.notes]).strip())
	if not thread.archived and not (thread.locked and staff) :
		return Result(False, "This post is already open.")
	changes = {"archived" : False}
	if staff and thread.locked :
		expect_lock_change(thread)
		changes["locked"] = False
	failed = await _edit(thread, reason=f"Reopened by {by}", **changes)
	if failed :
		bot_locks.discard(thread.id)
		return failed
	if "locked" in changes :
		ForumThreadTransactions().update(thread.id, staff_locked=False)
	await send_message(thread, f"🔓 Reopened by {by.mention}.")
	return Result(True, "Reopened.")


async def handover(thread: discord.Thread, post: ForumThreads, by: discord.Member, to: discord.abc.User) -> Result :
	if not can_control(by, post, thread) :
		return _refused("hand over")
	if to.bot :
		return Result(False, "A post can't be handed to a bot.")
	if to.id == post.owner_id :
		return Result(False, f"{to.mention} already owns this post.")
	ForumThreadTransactions().update(thread.id, owner_id=to.id)
	await send_message(thread, f"🤝 {by.mention} handed this post over to {to.mention}. They own it now.")
	await PostCompanion.refresh(thread)
	return Result(True, f"Handed over to {to.mention}.")


async def lock(thread: discord.Thread, post: ForumThreads, by: discord.Member, locked: bool) -> Result :
	if not Solved.is_staff(by, thread) :
		return Result(False, "Only staff can lock or unlock posts.")
	if thread.locked == locked :
		return Result(False, f"This post is already {'locked' if locked else 'unlocked'}.")
	expect_lock_change(thread)
	failed = await _edit(thread, locked=locked, reason=f"{'Locked' if locked else 'Unlocked'} by {by}")
	if failed :
		bot_locks.discard(thread.id)
		return failed
	ForumThreadTransactions().update(thread.id, staff_locked=locked)
	await send_message(thread, f"{'🔐 Locked' if locked else '🔓 Unlocked'} by staff ({by.mention}).")
	return Result(True, "Locked." if locked else "Unlocked.")


def note_lock_change(thread_id: int, locked: bool) -> None :
	"""Called by the thread-update listener: a lock change the bot didn't make is a staff action."""
	if thread_id in bot_locks :
		bot_locks.discard(thread_id)
		return
	ForumThreadTransactions().update(thread_id, staff_locked=locked)
