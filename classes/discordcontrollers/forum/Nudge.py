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

Tickets (section 07) have a shorter ladder of their own, on in every server with the Tickets module, in forums and in
private threads: asked after 2 quiet days, closed a day later. classes/tickets/Tickets.py says how to ask and close.
Their posts are left alone by the forum's ladder.
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import discord
from discord_py_utilities.messages import send_message, send_response

from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.KeepAlive import Kept
from classes.discordcontrollers.forum.PostThreads import close_post, fetch_thread, track_existing
from classes.kernel.Queue import Queue
from classes.tickets.common import ThreadGone, find_thread
from database.database import Forums, ForumThreads, Tickets
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.ForumTransactions import ForumTransactions
from database.transactions.TicketTransactions import TicketTransactions
from views.forum import PostCompanion

STALE_TAG_NAME = "Stale"
ASKED, STALE = 1, 2  # forum_threads.nudge_stage; 0 is a post the ladder hasn't reached
MAX_PER_RUN = 20  # steps per forum per hour, so turning it on in an old forum doesn't ping hundreds at once
HISTORY = 25
MAX_DAYS = 90
# A quiet ticket closes after 3 days in all.
TICKET_ASK_DAYS, TICKET_CLOSE_DAYS = 2, 1


def stale_tag(forum: discord.ForumChannel) -> discord.ForumTag | None :
	"""The forum's chosen Stale tag, else a tag named Stale, else None."""
	settings = ForumTransactions().get(forum.id)
	if settings and settings.stale_tag_id and (tag := forum.get_tag(settings.stale_tag_id)) :
		return tag
	return discord.utils.find(lambda t : t.name.strip().lower() == STALE_TAG_NAME.lower(), forum.available_tags)


async def set_up(forum: discord.ForumChannel, by: discord.abc.User, enabled: bool, ask_days: int | None = None,
                 stale_days: int | None = None, close_days: int | None = None) -> str :
	"""Switches the ladder on or off, with the days that are given. Makes the Stale tag; returns why if it can't."""
	days = {"nudge_ask_days" : ask_days, "nudge_stale_days" : stale_days, "nudge_close_days" : close_days}
	settings = {"nudge_enabled" : enabled, **{name : value for name, value in days.items() if value is not None}}
	problem, tag = "", stale_tag(forum)
	if enabled and tag is None :
		try :
			tag = await forum.create_tag(name=STALE_TAG_NAME, emoji="💤", moderated=True,
			                             reason=f"Nudge ladder, set up by {by}")
		except discord.Forbidden :
			problem = ("There is no Stale tag, and I need Manage Channels to create it. That step is skipped until there "
			           "is one.")
		except discord.HTTPException as e :
			problem = f"Discord refused the Stale tag ({e.text}). That step is skipped until there is one."
	if tag :
		settings["stale_tag_id"] = tag.id
	ForumTransactions().set_settings(forum.id, **settings)
	return problem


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
	tickets = {ticket.thread_id for ticket in TicketTransactions().open_for(forum.guild.id)}
	queued = 0
	for thread in forum.threads :
		if queued >= MAX_PER_RUN :
			break
		if _skipped(thread) or thread.id in kept.threads or thread.id in tickets :
			continue
		post = posts.get(thread.id) or track_existing(thread)
		if post is not None and is_due(post, settings, now) :
			Queue().add(step(thread), priority=0)
			queued += 1
	return queued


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


async def on_reopened(bot: discord.Client, thread_id: int) -> None :
	"""A post that was closed on purpose is open again. Its row already starts over (clear_closed)."""
	thread = await fetch_thread(bot, thread_id)
	if thread is not None :
		await remove_stale_tag(thread)


async def keep_open(interaction: discord.Interaction, post: ForumThreads) -> None :
	"""The Keep open button."""
	if interaction.user.id != post.owner_id and not Solved.is_staff(interaction.user, interaction.channel) :
		await send_response(interaction, "Only the post's owner and staff can use this. Replying also keeps it open.",
		                    ephemeral=True)
		return
	await interaction.response.edit_message(content=f"💬 {interaction.user.mention} is keeping this post open.",
	                                        view=None)
	await reset(interaction.channel, post)


# == Tickets ==

@dataclass(frozen=True)
class TicketLadder :
	"""What the steps do for a ticket. Each gets the ticket and its thread; gone() is for a deleted thread."""
	ask: Callable[[Tickets, discord.Thread], Awaitable[None]]
	close: Callable[[Tickets, discord.Thread], Awaitable[None]]
	gone: Callable[[Tickets], Awaitable[None]]


def ticket_due(ticket: Tickets, now: datetime) -> bool :
	if ticket.nudge_stage == ASKED :
		return (ticket.nudged_at or ticket.last_activity_at) <= now - timedelta(days=TICKET_CLOSE_DAYS)
	return ticket.last_activity_at <= now - timedelta(days=TICKET_ASK_DAYS)


def check_tickets(guild: discord.Guild, ladder: TicketLadder) -> int :
	"""Queues the steps that are due for the server's open tickets; called hourly. Returns how many."""
	now = datetime.now(timezone.utc)
	due = [ticket for ticket in TicketTransactions().open_for(guild.id) if ticket_due(ticket, now)][:MAX_PER_RUN]
	# Only a ticket that staff keep alive itself: in a kept channel, tickets still close.
	kept = Kept(guild.id).threads if due else set()
	due = [ticket for ticket in due if ticket.thread_id not in kept]
	for ticket in due :
		Queue().add(ticket_step(guild, ticket.id, ladder), priority=0)
	return len(due)


async def ticket_step(guild: discord.Guild, ticket_id: int, ladder: TicketLadder) -> None :
	"""Takes the ticket's next step, if it's still due by the time the queue gets here."""
	tickets = TicketTransactions()
	ticket, now = tickets.get(ticket_id), datetime.now(timezone.utc)
	if ticket is None or ticket.closed_at is not None or not ticket_due(ticket, now) :
		return
	try :
		thread = await find_thread(guild, ticket.thread_id)
	except ThreadGone :
		await ladder.gone(ticket)
		return
	if thread is None :
		return
	last = await _last_reply(thread)
	if last and last > ticket.last_activity_at :
		tickets.touch(thread.id, last)
		ticket = tickets.get(ticket_id)
		if not ticket_due(ticket, now) :
			return
	if ticket.nudge_stage == ASKED :
		await ladder.close(ticket, thread)
	else :
		await ladder.ask(ticket, thread)
		tickets.update(ticket_id, nudge_stage=ASKED, nudged_at=now)


async def _missing_permission(thread: discord.Thread) -> None :
	logging.info(f"Missing Manage Threads for the nudge ladder in {thread.guild.id}/{thread.id}")
	await Solved.PermissionNotice.notify(thread.guild, channel=thread.parent or thread, missing=["manage_threads"],
	                                     purpose="tag and close quiet posts")


# On the ladder's own message, never on the companion message.
PostCompanion.add_button("keep_open", "Keep open", keep_open, show=lambda context : False)
