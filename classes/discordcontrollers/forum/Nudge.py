"""The nudge ladder for quiet forum posts (section 02, roadmap item 1; runbook item 02-7).

Per forum, off by default (/forum nudge). The hourly forum task looks at the forum's open posts:

    quiet for nudge_ask_days (3)      -> asks the owner "still need help?", with Keep open and Mark solved buttons
    nudge_stale_days (4) after that   -> adds the forum's Stale tag
    nudge_close_days (7) after that   -> closes the post (not deleted)

Any reply by a member, or Keep open, starts over. Each step counts from the step before it, so a post never goes
through two steps at once, also not when the bot was down or the ladder was just turned on. Before a step, the
post's own history is checked, so a reply that came in while the bot was down counts.

Left alone: solved and kept-alive posts, pinned posts, locked posts (nobody could reply) and posts that are already archived.
Runs beside the clean-up types, which delete.
"""
import logging
from datetime import datetime, timedelta, timezone

import discord
from discord_py_utilities.messages import send_message, send_response

from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.KeepAlive import Kept
from classes.discordcontrollers.forum.PostThreads import close_post, fetch_thread
from classes.kernel.Queue import Queue
from database.database import Forums, ForumThreads
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.ForumTransactions import ForumTransactions
from views.forum import PostCompanion

STALE_TAG_NAME = "Stale"
ASKED, STALE = 1, 2  # forum_threads.nudge_stage; 0 is a post the ladder hasn't reached
MAX_PER_RUN = 20  # steps per forum per hour, so turning it on in an old forum doesn't ping hundreds at once
HISTORY = 25


def stale_tag(forum: discord.ForumChannel) -> discord.ForumTag | None :
	"""The forum's chosen Stale tag, else a tag named Stale, else None."""
	settings = ForumTransactions().get(forum.id)
	if settings and settings.stale_tag_id and (tag := forum.get_tag(settings.stale_tag_id)) :
		return tag
	return discord.utils.find(lambda t : t.name.strip().lower() == STALE_TAG_NAME.lower(), forum.available_tags)


def is_due(post: ForumThreads, settings: Forums, now: datetime) -> bool :
	"""Whether the post's next step is due."""
	if post.solved_at is not None :
		return False
	if post.nudge_stage == ASKED :
		since, days = post.nudged_at, settings.nudge_stale_days
	elif post.nudge_stage == STALE :
		since, days = post.nudged_at, settings.nudge_close_days
	else :
		since, days = post.last_activity_at, settings.nudge_ask_days
	return (since or post.last_activity_at) <= now - timedelta(days=days)


def _skipped(thread: discord.Thread) -> bool :
	return thread.archived or thread.locked or thread.flags.pinned


def check_forum(forum: discord.ForumChannel, settings: Forums) -> int :
	"""Queues the steps that are due in this forum; called hourly. Returns how many."""
	if not settings.nudge_enabled :
		return 0
	now = datetime.now(timezone.utc)
	kept = Kept(forum.guild.id)
	if forum.id in kept.channels :
		return 0
	posts = ForumThreadTransactions().for_forum(forum.id)
	queued = 0
	for thread in forum.threads :
		if queued >= MAX_PER_RUN :
			break
		if _skipped(thread) or thread.id in kept.threads :
			continue
		post = posts.get(thread.id) or _track(thread)
		if post is not None and is_due(post, settings, now) :
			Queue().add(step(thread), priority=0)
			queued += 1
	return queued


def _track(thread: discord.Thread) -> ForumThreads | None :
	"""Starts tracking a post from before the bot tracked posts. Its quiet time counts from when it was made;
	step() corrects that from its history."""
	if not thread.owner_id :
		return None
	ForumThreadTransactions().add(thread.id, thread.guild.id, thread.parent_id, thread.owner_id)
	if thread.created_at :
		ForumThreadTransactions().update(thread.id, last_activity_at=thread.created_at)
	return ForumThreadTransactions().get(thread.id)


async def _last_reply(thread: discord.Thread) -> datetime | None :
	async for message in thread.history(limit=HISTORY) :
		if not message.author.bot and not message.is_system() :
			return message.created_at
	return None


async def step(thread: discord.Thread) -> None :
	"""Takes the post's next step, if it's still due by the time the queue gets here."""
	posts = ForumThreadTransactions()
	settings, post = ForumTransactions().get(thread.parent_id), posts.get(thread.id)
	now = datetime.now(timezone.utc)
	if post is None or settings is None or not settings.nudge_enabled or _skipped(thread) \
			or not is_due(post, settings, now) :
		return
	last = await _last_reply(thread)
	if last and last > post.last_activity_at :
		await reset(thread, post, at=last)
		post = posts.get(thread.id)
		if not is_due(post, settings, now) :
			return
	if post.nudge_stage == ASKED :
		await _mark_stale(thread)
		posts.update(thread.id, nudge_stage=STALE, nudged_at=now)
	elif post.nudge_stage == STALE :
		await _close(thread, settings)
	else :
		await _ask(thread, post, settings)
		posts.update(thread.id, nudge_stage=ASKED, nudged_at=now)


async def _ask(thread: discord.Thread, post: ForumThreads, settings: Forums) -> None :
	days = settings.nudge_stale_days + settings.nudge_close_days
	view = discord.ui.View(timeout=None)
	view.add_item(PostCompanion.CompanionButton("keep_open", thread.id, "Keep open", discord.ButtonStyle.primary, "💬"))
	view.add_item(PostCompanion.CompanionButton("solve", thread.id, "Mark solved", discord.ButtonStyle.green, "✅"))
	await send_message(thread, f"👋 <@{post.owner_id}>, it has been quiet here. Do you still need help? Reply or press "
	                           f"**Keep open** to keep this post open. Otherwise it closes in {days} days.", view=view)


async def _mark_stale(thread: discord.Thread) -> None :
	tag = stale_tag(thread.parent)
	if tag is None or len(thread.applied_tags) >= Solved.MAX_TAGS or any(t.id == tag.id for t in thread.applied_tags) :
		return
	try :
		await thread.add_tags(tag, reason="Nudge ladder: still quiet")
	except discord.Forbidden :
		await _missing_permission(thread)


async def _close(thread: discord.Thread, settings: Forums) -> None :
	# Checked first: otherwise a refused close would repeat the message every hour.
	if not thread.permissions_for(thread.guild.me).manage_threads :
		await _missing_permission(thread)
		return
	days = settings.nudge_ask_days + settings.nudge_stale_days + settings.nudge_close_days
	await send_message(thread, f"🔒 Closed after {days} quiet days. Send a message to open it again.")
	await close_post(thread, "Nudge ladder: no reply")


async def reset(thread: discord.Thread, post: ForumThreads, at: datetime | None = None) -> None :
	"""The post is active again: back to the start of the ladder, without the Stale tag."""
	ForumThreadTransactions().update(thread.id, last_activity_at=at or datetime.now(timezone.utc), nudge_stage=0,
	                                 nudged_at=None)
	if post.nudge_stage >= STALE :
		await remove_stale_tag(thread)


async def remove_stale_tag(thread: discord.Thread) -> None :
	if not isinstance(thread.parent, discord.ForumChannel) or not thread.applied_tags :
		return
	tag = stale_tag(thread.parent)
	if tag is None or not any(t.id == tag.id for t in thread.applied_tags) :
		return
	try :
		await thread.remove_tags(tag, reason="Nudge ladder: active again")
	except discord.Forbidden :
		await _missing_permission(thread)


async def on_reply(message: discord.Message) -> None :
	"""A member wrote in a post."""
	post = ForumThreadTransactions().get(message.channel.id)
	if post is not None :
		await reset(message.channel, post, at=message.created_at)


async def on_reopened(bot: discord.Client, thread_id: int) -> None :
	"""A post that was closed on purpose is open again. Its row already starts over (clear_closed)."""
	thread = await fetch_thread(bot, thread_id)
	if thread is not None :
		await remove_stale_tag(thread)


async def keep_open(interaction: discord.Interaction, post: ForumThreads) -> None :
	"""The Keep open button."""
	if interaction.user.id != post.owner_id and not Solved.is_staff(interaction.user) :
		await send_response(interaction, "Only the post's owner and staff can use this. Replying also keeps it open.",
		                    ephemeral=True)
		return
	await interaction.response.edit_message(content=f"💬 {interaction.user.mention} is keeping this post open.",
	                                        view=None)
	await reset(interaction.channel, post)


async def _missing_permission(thread: discord.Thread) -> None :
	logging.info(f"Missing Manage Threads for the nudge ladder in {thread.guild.id}/{thread.id}")
	await Solved.PermissionNotice.notify(thread.guild, channel=thread.parent or thread, missing=["manage_threads"],
	                                     purpose="tag and close quiet posts")


# On the ladder's own message, never on the companion message.
PostCompanion.add_button("keep_open", "Keep open", keep_open, show=lambda context : False)
