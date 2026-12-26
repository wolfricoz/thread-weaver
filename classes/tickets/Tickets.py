"""Opening and closing tickets (section 07, runbook item 07-3).

A ticket is a thread: a private one with the member and the staff role of its type, or a post in a forum. The `tickets`
table only has its record (who, which type, when, who closed it and why) and never what was said. The record is deleted
90 days after the ticket closed; the thread stays on Discord.

- One open ticket per member per type. TicketTransactions.open() saves the record before the thread is made, and the
  database refuses a second one, so two clicks at once still make one ticket.
- Staff are the members with the type's staff role, and those with the scope "tickets.handle" (they still have to get into
  the thread). The member can close and reopen their own ticket.
- Claim marks who is handling a ticket: in the thread, on its buttons and in the log. Only that person and the scope
  "tickets.unclaim" can release it.
- A closed ticket is locked and archived. A quiet one closes after 3 days, through the ladder in
  classes/discordcontrollers/forum/Nudge.py; tasks/TicketTask.py starts that every hour.
- Work that takes more than one call to Discord goes through the queue: see answer().
- The functions raise Refused, with a text for whoever asked.
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial

import discord

from classes.analytics import Counters
from classes.analytics.Counters import Metric
from classes.automation.common import Refused
from classes.automation.context import member_context
from classes.discordcontrollers.forum import Nudge
from classes.discordcontrollers.forum.PostThreads import bot_locks, close_post, expect_lock_change
from classes.kernel import Modules, StaffScopes
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Roles import safe_name
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.RetentionPolicy import TICKET_RETENTION_DAYS
from classes.templating import fit, render
from classes.tickets import Panels, TranscriptSettings
from classes.tickets.common import ThreadGone, Window, find_thread
from database.database import Tickets, TicketTypes
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.TicketTransactions import TicketTransactions
from views.forum.TemplateModal import TemplateModal
from views.tickets import TicketControls

# Where a ticket came from (tickets.source). In a modmail ticket the member is in their DMs, not in the thread.
PANEL, MODMAIL = "panel", "modmail"

DEFAULT_OPENING = "Hi {user}, thanks for your message. Tell us what it's about, and the staff will answer here."
MAX_MESSAGE = 2000
ARCHIVE_MINUTES = 10080  # Discord archives a quiet thread after a week; the ladder is earlier
NO_PINGS = discord.AllowedMentions.none()

# Tickets one member can open on one server.
_openings = Window(5, 3600)
# Staff hear once an hour that a type is broken.
_problems = Window(1, 3600)

# Runs when a ticket closes, while its thread is still open and complete: BEFORE_ARCHIVE.append(fn), where fn is async
# (Tickets, discord.Thread) -> None. A failing one doesn't stop the closing.
BEFORE_ARCHIVE: list[Callable[[Tickets, discord.Thread], Awaitable[None]]] = []
# Runs once a ticket is closed and archived: transcripts (item 07-5). A normal function that starts its own work.
AFTER_CLOSE: list[Callable[[Tickets, discord.Thread], None]] = []


@dataclass(frozen=True)
class Contact :
	"""What modmail does differently. Set by classes/tickets/Modmail.py, which needs this file to load."""
	check: Callable[[discord.Guild, int], None]  # raises Refused for a blocked member (their id)
	make: Callable[[Tickets, TicketTypes, discord.Member, discord.Embed | None], Awaitable[discord.Thread]]
	# Tells the member something by DM; keep=True adds the button that keeps the conversation open.
	tell: Callable[..., Awaitable[None]]


contact: Contact | None = None


def reset() -> None :
	"""Forgets who opened what recently. For tests."""
	_openings.reset()
	_problems.reset()


# == Answering ==

async def answer(interaction: discord.Interaction, work: Callable[[], Awaitable[str]]) -> None :
	"""Acknowledges the interaction and queues the work, whose text is the private answer.

	The work is a function without arguments, because the queue logs the arguments of a task that fails, and those can be
	what a member wrote."""
	await interaction.response.defer(ephemeral=True, thinking=True)
	Queue().add(_work(interaction, work), priority=2)


async def _work(interaction: discord.Interaction, work: Callable[[], Awaitable[str]]) -> None :
	try :
		text = await work()
	except Refused as refused :
		text = str(refused)
	except Exception as e :
		logging.error(f"A ticket action failed in {interaction.guild_id}: {type(e).__name__}", exc_info=True)
		text = "Something went wrong; the error has been logged."
	try :
		await say(interaction, text)
	except discord.HTTPException as e :  # the interaction expired after 15 minutes in a long queue
		logging.warning(f"Could not answer about a ticket in {interaction.guild_id}: {type(e).__name__}")


# == Who ==

def is_staff(member: discord.Member, kind: TicketTypes | None, thread: discord.Thread | None) -> bool :
	if kind is not None and any(role.id == kind.staff_role_id for role in getattr(member, "roles", ())) :
		return True
	return StaffScopes.has_scope(member, StaffScopes.HANDLE_TICKETS, thread)


def _type_name(ticket: Tickets) -> str :
	kind = TicketTransactions().type(ticket.type_id)
	return kind.name if kind else "removed type"


def _check_may(ticket: Tickets, member: discord.Member, thread: discord.Thread | None) -> None :
	"""For closing and reopening: the member who opened it, and staff."""
	if member.id != ticket.opener_id and not is_staff(member, TicketTransactions().type(ticket.type_id), thread) :
		raise Refused("Only the member who opened this ticket and staff can do that.")


# == What the member is told ==

def what_is_kept(guild: discord.Guild, kind: TicketTypes, ticket: Tickets | None = None) -> str :
	"""What is stored of a ticket, as told to the member when it opens. It has to be true. Without a ticket: of a new one."""
	if terms := TranscriptSettings.promised(guild.id, ticket.id if ticket else None) :
		return TranscriptSettings.what_is_kept(terms, kind.contact)
	if kind.contact :
		return (f"Your messages are passed on to a private thread on the server. It stays there after the conversation ends, "
		        f"until the server's staff delete it. I don't store what is written. I do keep a record of the conversation (who "
		        f"started it, when, who handled it and why it was closed) until {TICKET_RETENTION_DAYS} days after it ends.")
	return (f"When it's closed, this thread stays on Discord until the server's staff delete it. I don't store what is written "
	        f"here. I do keep a record of the ticket (who opened it, when, who handled it and why it was closed) until "
	        f"{TICKET_RETENTION_DAYS} days after it closes.")


def who_reads(guild: discord.Guild, kind: TicketTypes) -> str :
	role = guild.get_role(kind.staff_role_id)
	parent = guild.get_channel(kind.parent_id)
	if kind.mode == Panels.FORUM :
		who = "Everyone on the server" if Panels.everyone_reads(parent) else f"Everyone who can see {parent.mention}"
		return f"⚠️ This ticket is not private. {who} can read it."
	if kind.contact :
		return f"Only **{safe_name(role.name)}** and members who manage the staff's threads can read what you send."
	return f"Only you, **{safe_name(role.name)}** and members who manage this channel's threads can read this ticket."


def notice(guild: discord.Guild, kind: TicketTypes, ticket: Tickets | None = None) -> str :
	return f"-# {who_reads(guild, kind)} {what_is_kept(guild, kind, ticket)}"


def _opening(ticket: Tickets, kind: TicketTypes, member: discord.Member) -> str :
	"""The first message: who it's for, the server's text and the notice, which always fits."""
	guild = member.guild
	top, bottom = f"{member.mention} <@&{kind.staff_role_id}>\n", f"\n\n{notice(guild, kind, ticket)}"
	context = {**member_context(member, guild), "ticket" : ticket.number}
	return top + fit(render(kind.opening_message or DEFAULT_OPENING, context), MAX_MESSAGE - len(top) - len(bottom)) + bottom


def answers_embed(questions: list[tuple[str, bool]], answers: list[str]) -> discord.Embed :
	"""What the member filled in. In an embed, mentions don't ping."""
	embed = discord.Embed(title="Answers", colour=discord.Colour.blurple())
	for (question, _), text in zip(questions, answers) :
		embed.add_field(name=question, value=text or "*No answer*", inline=False)
	return embed


# == Opening ==

async def begin(interaction: discord.Interaction, kind: TicketTypes) -> None :
	"""A member pressed the button of a type: warns them if the ticket is public, asks the form, then opens it."""
	member = interaction.user
	if existing := await _open_one(member.guild, member.id, kind.id) :
		raise Refused(_already(kind, existing))
	_check_can_open(kind, member)
	if kind.mode == Panels.FORUM :
		await interaction.response.send_message(
			f"{who_reads(member.guild, kind)} That goes for your name, your answers and everything you send.", ephemeral=True,
			allowed_mentions=NO_PINGS, view=TicketControls.ConfirmPublic(partial(_ask, kind=kind)))
		return
	await _ask(interaction, kind)


def _already(kind: TicketTypes, ticket: Tickets) -> str :
	if kind.contact :
		return "You're already talking to the staff. Go on in your direct messages with me."
	return f"You already have an open ticket of this kind: <#{ticket.thread_id}>"


async def _ask(interaction: discord.Interaction, kind: TicketTypes) -> None :
	questions = kind.questions

	async def submitted(inter: discord.Interaction, answers: list[str]) -> None :
		await answer(inter, lambda : _opened(inter.user, kind, answers_embed(questions, answers) if answers else None))

	if not questions :
		await submitted(interaction, [])
		return
	form = TemplateModal(questions, submitted)
	form.title = kind.name
	await interaction.response.send_modal(form)


async def _opened(member: discord.Member, kind: TicketTypes, form: discord.Embed | None) -> str :
	thread = await open_ticket(member, kind.id, form)
	if kind.contact :
		return "I sent you a direct message. Write to the staff there."
	return f"Your ticket is open: {thread.mention}"


async def _open_one(guild: discord.Guild, member_id: int, type_id: int) -> Tickets | None :
	"""The member's open ticket of this type. One whose thread was deleted while the bot was away is closed first."""
	ticket = TicketTransactions().open_of(member_id, type_id)
	if ticket is None or ticket.thread_id is None :
		return None
	try :
		await find_thread(guild, ticket.thread_id)
	except ThreadGone :
		forget(guild, ticket)
		return None
	return ticket


def _check_can_open(kind: TicketTypes, member: discord.Member) -> None :
	guild, parent = member.guild, member.guild.get_channel(kind.parent_id)
	if kind.contact :
		contact.check(guild, member.id)
	if why := Panels.problem_of(guild, kind) :
		told = not _problems.allows(kind.id) or LogRouter.post(
			guild, LogCategory.MODERATION, entries.ticket_problem(kind.name, why))
		raise Refused("This ticket can't be opened now. " + ("The staff have been told what to fix." if told
		                                                     else "Please tell the server's staff."))
	if kind.contact :  # they don't have to get into the thread
		return
	allowed = parent.permissions_for(member)
	if not allowed.view_channel or not allowed.send_messages_in_threads :
		raise Refused("You can't open this ticket: you have no access to the channel it would be in.")


async def open_ticket(member: discord.Member, type_id: int, form: discord.Embed | None = None) -> discord.Thread :
	"""Opens a ticket for the member. `form` has their answers. Raises Refused with a reason for the member."""
	guild, rows = member.guild, TicketTransactions()
	kind = rows.type(type_id)  # it can have changed while they filled in the form
	if kind is None or not Modules.is_enabled(guild.id, Modules.TICKETS) :
		raise Refused("This kind of ticket no longer exists.")
	_check_can_open(kind, member)
	if existing := await _open_one(guild, member.id, kind.id) :
		raise Refused(_already(kind, existing))
	if not _openings.allows((guild.id, member.id)) :
		raise Refused("You opened a lot of tickets in a short time. Try again in an hour.")
	ticket = rows.open(guild.id, kind.id, member.id, MODMAIL if kind.contact else PANEL)
	if ticket is None :
		raise Refused("You already have an open ticket of this kind.")
	try :
		TranscriptSettings.agree(guild.id, ticket.id)
		make = contact.make if kind.contact else _make_post if kind.mode == Panels.FORUM else _make_thread
		thread = await make(ticket, kind, member, form)
	except Exception as e :
		rows.discard(ticket.id)
		if not isinstance(e, discord.HTTPException) :
			raise
		logging.warning(f"Could not open a ticket in {guild.id}: {type(e).__name__} {e.status} {e.code}")
		raise Refused("Discord didn't let me open the ticket. Try again later, or tell the server's staff.") from None
	log_opened(ticket, kind, thread)
	return thread


def log_opened(ticket: Tickets, kind: TicketTypes, thread: discord.Thread) -> None :
	Counters.bump(ticket.server_id, Metric.TICKETS_OPENED)
	_log(thread.guild, ticket, "opened", thread=thread)


def thread_name(ticket: Tickets, kind: TicketTypes, member: discord.abc.User) -> str :
	return f"#{ticket.number} {kind.name} · {member.name}"[:100]


def _mentions(member: discord.Member, kind: TicketTypes) -> discord.AllowedMentions :
	"""Mentioning the staff role in a private thread is what adds its members."""
	return discord.AllowedMentions(everyone=False, users=[member], roles=[discord.Object(kind.staff_role_id)],
	                               replied_user=False)


async def _make_thread(ticket: Tickets, kind: TicketTypes, member: discord.Member,
                       form: discord.Embed | None) -> discord.Thread :
	thread = await create_private_thread(member.guild, ticket, kind, member)
	try :
		await thread.add_user(member)
		message = await thread.send(_opening(ticket, kind, member), view=TicketControls.controls(ticket),
		                            allowed_mentions=_mentions(member, kind), **({"embed" : form} if form else {}))
	except discord.HTTPException :
		await drop_thread(thread)
		raise
	TicketTransactions().update(ticket.id, thread_id=thread.id, controls_id=message.id)
	return thread


async def create_private_thread(guild: discord.Guild, ticket: Tickets, kind: TicketTypes,
                                member: discord.abc.User) -> discord.Thread :
	# Not invitable: the member can't bring others in.
	return await guild.get_channel(kind.parent_id).create_thread(
		name=thread_name(ticket, kind, member), type=discord.ChannelType.private_thread, invitable=False,
		auto_archive_duration=ARCHIVE_MINUTES, reason=f"Ticket #{ticket.number}")


async def drop_thread(thread: discord.Thread) -> None :
	"""Removes a thread that didn't become a ticket."""
	try :
		await thread.delete()
	except discord.HTTPException as e :
		logging.warning(f"Could not remove an unfinished ticket {thread.id} in {thread.guild.id}: {type(e).__name__}")


async def _make_post(ticket: Tickets, kind: TicketTypes, member: discord.Member,
                     form: discord.Embed | None) -> discord.Thread :
	forum = member.guild.get_channel(kind.parent_id)
	tag = Panels.forum_tag(forum, kind.name)
	created = await forum.create_thread(
		name=thread_name(ticket, kind, member), content=_opening(ticket, kind, member), view=TicketControls.controls(ticket),
		allowed_mentions=_mentions(member, kind), applied_tags=[tag] if tag else [], auto_archive_duration=ARCHIVE_MINUTES,
		reason=f"Ticket #{ticket.number}", **({"embed" : form} if form else {}))
	TicketTransactions().update(ticket.id, thread_id=created.thread.id, controls_id=created.message.id)
	# Followed like any other post, so that close_post() can mark it as closed on purpose.
	ForumThreadTransactions().add(created.thread.id, member.guild.id, forum.id, member.id)
	return created.thread


# == Claiming ==

async def press_claim(interaction: discord.Interaction, ticket: Tickets) -> None :
	check_open(ticket)
	check_staff(ticket, interaction.user, interaction.channel)
	await answer(interaction, lambda : claim_by(ticket.id, interaction.guild, interaction.user))


async def press_unclaim(interaction: discord.Interaction, ticket: Tickets) -> None :
	check_open(ticket)
	_check_may_unclaim(ticket, interaction.user, interaction.channel)
	await answer(interaction, lambda : unclaim_by(ticket.id, interaction.guild, interaction.user))


def check_staff(ticket: Tickets, member: discord.Member, thread: discord.Thread | None) -> None :
	if not is_staff(member, TicketTransactions().type(ticket.type_id), thread) :
		raise Refused("Only staff can do that.")
	if member.id == ticket.opener_id :
		raise Refused("This is your own ticket, so someone else has to handle it.")


def _check_may_unclaim(ticket: Tickets, member: discord.Member, thread: discord.Thread | None) -> None :
	if ticket.claimed_by is None :
		raise Refused("Nobody has claimed this ticket.")
	if member.id != ticket.claimed_by and not StaffScopes.has_scope(member, StaffScopes.UNCLAIM_TICKETS, thread) :
		raise Refused(f"Only <@{ticket.claimed_by}> and senior staff can release this ticket.")


async def claim_by(ticket_id: int, guild: discord.Guild, by: discord.Member) -> str :
	"""Someone takes a ticket; returns the answer for them."""
	rows = TicketTransactions()
	ticket = rows.get(ticket_id)
	check_open(ticket)
	thread = await open_thread(guild, ticket)
	check_staff(ticket, by, thread)
	if not rows.claim(ticket.id, by.id) :
		taken = rows.get(ticket.id)
		check_open(taken)
		raise Refused("You already claimed this ticket." if taken.claimed_by == by.id else
		              f"<@{taken.claimed_by}> already claimed this ticket.")
	await _show_claim(ticket, thread, f"🙋 {by.mention} is handling this ticket.")
	_log(guild, ticket, "claimed", f"by {by.mention}")
	return f"You claimed ticket #{ticket.number}."


async def unclaim_by(ticket_id: int, guild: discord.Guild, by: discord.Member) -> str :
	"""Someone releases a ticket; returns the answer for them."""
	rows = TicketTransactions()
	ticket = rows.get(ticket_id)
	check_open(ticket)
	thread = await open_thread(guild, ticket)
	_check_may_unclaim(ticket, by, thread)
	if not rows.unclaim(ticket.id, ticket.claimed_by) :
		raise Refused("This ticket just changed. Try again.")
	whose = "" if by.id == ticket.claimed_by else f" from <@{ticket.claimed_by}>"
	await _show_claim(ticket, thread, f"↩️ {by.mention} released this ticket{whose}. Someone else can claim it.")
	_log(guild, ticket, "released", f"by {by.mention}")
	return f"Ticket #{ticket.number} can be claimed again."


async def open_thread(guild: discord.Guild, ticket: Tickets) -> discord.Thread :
	try :
		return await _thread_of(guild, ticket)
	except ThreadGone :
		forget(guild, ticket)
		raise Refused("This ticket's thread was deleted.") from None


async def _show_claim(ticket: Tickets, thread: discord.Thread, text: str) -> None :
	"""The claim is saved by now, so a refusal by Discord is only logged: the next refresh shows it."""
	try :
		await thread.send(text, allowed_mentions=NO_PINGS)
		if ticket.controls_id :
			await thread.get_partial_message(ticket.controls_id).edit(
				view=TicketControls.controls(TicketTransactions().get(ticket.id)))
	except discord.HTTPException as e :
		logging.warning(f"Could not show who handles ticket {ticket.id} in {thread.guild.id}: {type(e).__name__}")


# == Closing and reopening ==

async def press_close(interaction: discord.Interaction, ticket: Tickets) -> None :
	"""The Close button, and /ticket close without a reason."""
	check_open(ticket)
	_check_may(ticket, interaction.user, interaction.channel)
	kind = TicketTransactions().type(ticket.type_id)
	note = "The member gets it by DM." if kind.contact else "Everyone who can read the ticket sees it." \
		if kind.mode == Panels.FORUM else "The member and the staff see it."

	async def submitted(inter: discord.Interaction, reason: str) -> None :
		await answer(inter, lambda : close_by(ticket.id, inter.guild, inter.user, reason))

	await interaction.response.send_modal(TicketControls.CloseModal(ticket.number, note, submitted))


def check_open(ticket: Tickets | None) -> None :
	if ticket is None or ticket.closed_at is not None or ticket.thread_id is None :
		raise Refused("This ticket is already closed.")


async def _thread_of(guild: discord.Guild, ticket: Tickets) -> discord.Thread :
	thread = await find_thread(guild, ticket.thread_id)
	if thread is None :
		raise Refused("I can't see this ticket's thread. Check my permissions in its channel.")
	return thread


async def close_by(ticket_id: int, guild: discord.Guild, by: discord.Member, reason: str | None) -> str :
	"""Someone closes a ticket; returns the answer for them."""
	ticket = TicketTransactions().get(ticket_id)
	check_open(ticket)
	try :
		thread = await _thread_of(guild, ticket)
	except ThreadGone :
		forget(guild, ticket)
		return f"Closed ticket #{ticket.number}. Its thread was already deleted."
	_check_may(ticket, by, thread)
	await close(ticket, thread, by, reason)
	return f"Closed ticket #{ticket.number}."


async def close(ticket: Tickets, thread: discord.Thread, by: discord.Member | None, reason: str | None) -> None :
	"""Closes a ticket: marks it, tells everyone in it, then locks and archives the thread. `by` is None when the bot does
	it. If Discord refuses, the ticket stays open and this raises Refused."""
	guild, reason, rows = thread.guild, (reason or "").strip() or None, TicketTransactions()
	if not thread.permissions_for(guild.me).manage_threads :
		await PermissionNotice.notify(guild, channel=thread.parent, missing=["manage_threads"], purpose="close tickets")
		raise Refused("I need the **Manage Threads** permission to close a ticket.")
	if not rows.close(ticket.id, by.id if by else None, reason) :
		raise Refused("This ticket is already closed.")
	closed = rows.get(ticket.id)
	for hook in BEFORE_ARCHIVE :
		try :
			await hook(closed, thread)
		except Exception as e :
			logging.error(f"A step before closing ticket {ticket.id} failed: {type(e).__name__}", exc_info=True)
	message = None
	try :
		message = await thread.send(_closed_text(ticket, by, reason), view=TicketControls.reopen_button(ticket),
		                            allowed_mentions=NO_PINGS)
		await _archive(thread)
	except discord.NotFound :  # the thread was deleted just now, so the ticket is closed all the same
		pass
	except discord.HTTPException as e :
		logging.warning(f"Could not close ticket {ticket.id} in {guild.id}: {type(e).__name__} {e.status} {e.code}")
		rows.reopen(ticket.id)
		if message is not None :
			await _remove(message)
		raise Refused("Discord didn't let me close the ticket. Check my permissions in its channel.") from None
	_closed(guild, closed, by)
	if ticket.source == MODMAIL and (by is None or by.id != ticket.opener_id) :
		why = f"\n**Reason:** {reason}" if reason else ""
		await contact.tell(guild, ticket, f"🔒 Your conversation with the staff of **{safe_name(guild.name)}** was closed.{why}\n"
		                                  f"Send me a new message to start another one.")
	for hook in AFTER_CLOSE :
		try :
			hook(closed, thread)
		except Exception as e :
			logging.error(f"A step after closing ticket {ticket.id} failed: {type(e).__name__}", exc_info=True)


def _closed_text(ticket: Tickets, by: discord.Member | None, reason: str | None) -> str :
	who = f" by {by.mention}" if by else ""
	if by and ticket.source == MODMAIL and by.id == ticket.opener_id :
		who = " by the member"  # a mention can add them to the thread
	why = f"\n**Reason:** {reason}" if reason else ""
	return f"🔒 This ticket was closed{who}.{why}"


def _closed(guild: discord.Guild, ticket: Tickets, by: discord.Member | None) -> None :
	Counters.bump(guild.id, Metric.TICKETS_CLOSED)
	who = None if by is None else "by the member who opened it" if by.id == ticket.opener_id else f"by {by.mention}"
	handled = f" (claimed by <@{ticket.claimed_by}>)" if ticket.claimed_by else ""
	_log(guild, ticket, "closed" if by else "closed by itself", f"{who or ''}{handled}".strip())


async def _archive(thread: discord.Thread) -> None :
	"""Locked, so that a new message doesn't open it again."""
	if isinstance(thread.parent, discord.ForumChannel) :
		if not thread.locked :
			expect_lock_change(thread)
		try :
			await close_post(thread, "Ticket closed", locked=True)
		except discord.HTTPException :
			bot_locks.discard(thread.id)
			raise
	else :
		await thread.edit(archived=True, locked=True, reason="Ticket closed")


async def _remove(message: discord.Message) -> None :
	try :
		await message.delete()
	except discord.HTTPException :
		pass


def forget(guild: discord.Guild, ticket: Tickets) -> None :
	"""The ticket's thread was deleted: closes its record."""
	if TicketTransactions().close(ticket.id, None, "The thread was deleted") :
		Counters.bump(guild.id, Metric.TICKETS_CLOSED)
		_log(guild, ticket, "closed, because its thread was deleted", linked=False)


async def press_reopen(interaction: discord.Interaction, ticket: Tickets) -> None :
	_check_may(ticket, interaction.user, interaction.channel)
	await answer(interaction, lambda : reopen_by(ticket.id, interaction.guild, interaction.user))


async def reopen_by(ticket_id: int, guild: discord.Guild, by: discord.Member) -> str :
	"""Someone reopens a ticket; returns the answer for them."""
	rows = TicketTransactions()
	ticket = rows.get(ticket_id)
	if ticket is None or ticket.closed_at is None :
		raise Refused("This ticket is already open.")
	if rows.type(ticket.type_id) is None :
		raise Refused("This kind of ticket was removed, so the ticket can't be reopened.")
	try :
		thread = await _thread_of(guild, ticket)
	except ThreadGone :
		raise Refused("This ticket's thread was deleted.") from None
	_check_may(ticket, by, thread)
	if ticket.source == MODMAIL :
		try :
			contact.check(guild, ticket.opener_id)
		except Refused :
			raise Refused("This member is blocked from modmail. Use `/modmail unblock` first.") from None
	if not rows.reopen(ticket.id) :
		raise Refused("This member already has another open ticket of this kind. Close that one first.")
	if thread.locked and isinstance(thread.parent, discord.ForumChannel) :
		expect_lock_change(thread)
	try :
		await thread.edit(archived=False, locked=False, reason=f"Reopened by {by}")
		message = await thread.send(f"🔓 Reopened by {by.mention}.", view=TicketControls.controls(rows.get(ticket.id)),
		                            allowed_mentions=NO_PINGS)
	except discord.HTTPException as e :
		bot_locks.discard(thread.id)
		rows.update(ticket.id, closed_at=ticket.closed_at, closed_by=ticket.closed_by, close_reason=ticket.close_reason)
		logging.warning(f"Could not reopen ticket {ticket.id} in {guild.id}: {type(e).__name__} {e.status} {e.code}")
		raise Refused("Discord didn't let me reopen the ticket. Check my permissions in its channel.") from None
	rows.update(ticket.id, controls_id=message.id)
	_log(guild, ticket, "reopened", "by the member who opened it" if by.id == ticket.opener_id else f"by {by.mention}")
	if ticket.source == MODMAIL :
		await contact.tell(guild, ticket, f"🔓 The staff of **{safe_name(guild.name)}** opened your conversation again. What you "
		                                  f"write to me goes to them.")
	return f"Reopened ticket #{ticket.number}: {thread.mention}"


# == Quiet tickets ==

async def _ask_quiet(ticket: Tickets, thread: discord.Thread) -> None :
	hours = Nudge.TICKET_CLOSE_DAYS * 24
	if ticket.source == MODMAIL :
		await contact.tell(thread.guild, ticket, f"👋 It has been quiet between you and the staff of "
		                   f"**{safe_name(thread.guild.name)}**. Do you still need them? Write to me or press **Keep open**. "
		                   f"Otherwise this conversation closes in {hours} hours.", keep=True)
		return
	await thread.send(f"👋 <@{ticket.opener_id}>, it has been quiet here. Is this solved? Reply or press **Keep open** if not. "
	                  f"Otherwise this ticket closes in {hours} hours.", view=TicketControls.keep_button(ticket),
	                  allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, replied_user=False,
	                                                           users=[discord.Object(ticket.opener_id)]))


async def _close_quiet(ticket: Tickets, thread: discord.Thread) -> None :
	days = Nudge.TICKET_ASK_DAYS + Nudge.TICKET_CLOSE_DAYS
	try :
		await close(ticket, thread, None, f"It was quiet for {days} days.")
	except Refused as refused :
		logging.info(f"Quiet ticket {ticket.id} in {thread.guild.id} stays open: {refused}")


async def press_keep(interaction: discord.Interaction, ticket: Tickets) -> None :
	check_open(ticket)
	_check_may(ticket, interaction.user, interaction.channel)
	TicketTransactions().touch(ticket.thread_id, datetime.now(timezone.utc))
	await interaction.response.edit_message(content=f"💬 {interaction.user.mention} is keeping this ticket open.", view=None,
	                                        allowed_mentions=NO_PINGS)


def check_quiet(guild: discord.Guild) -> int :
	"""Called every hour for each server with the module on. Returns how many tickets had something due."""

	async def gone(ticket: Tickets) -> None :
		forget(guild, ticket)

	return Nudge.check_tickets(guild, Nudge.TicketLadder(ask=_ask_quiet, close=_close_quiet, gone=gone))


def on_message(message: discord.Message) -> None :
	"""A member or staff wrote in a thread: if it's a ticket, it isn't quiet."""
	thread = message.channel
	if not message.author.bot and not message.is_system() and thread.owner_id == thread.guild.me.id \
			and Modules.is_enabled(thread.guild.id, Modules.TICKETS) :
		TicketTransactions().touch(thread.id, message.created_at)


# == Log ==

def _log(guild: discord.Guild, ticket: Tickets, what: str, by: str | None = None, thread: discord.Thread | None = None,
         linked: bool = True) -> None :
	thread_id = thread.id if thread else ticket.thread_id if linked else None
	channel = thread or (guild.get_thread(ticket.thread_id) if ticket.thread_id else None)
	LogRouter.post(guild, LogCategory.MODERATION,
	               entries.ticket(thread_id, ticket.number, _type_name(ticket), what, by, channel=channel))


TicketControls.add_action("close", press_close)
TicketControls.add_action("reopen", press_reopen)
TicketControls.add_action("keep", press_keep)
TicketControls.add_action("claim", press_claim)
TicketControls.add_action("unclaim", press_unclaim)
