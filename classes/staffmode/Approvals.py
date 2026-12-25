"""Asking for approval, and answering (runbook item 17-3).

	await Approvals.request(member, 60, "Moving the event channels")      # /staffmode request; returns the reply
	await Approvals.answer(guild, row_id, member, True)                   # a click; returns the reply

- A request goes to everyone who can approve it by DM, and to the server's channel for it, with buttons that keep working
  after a restart (views/staffmode/ApprovalView.py).
- The first answer counts. The database decides which one that is, and all the messages then say what happened.
- Who may answer is asked at the click, never when the message is sent: refusal(). Nobody answers their own request,
  whatever else they are. That goes for the owner's list, for the approver role, and for denying too.
- Nobody answers within 15 minutes: denied. After that a button does nothing, also if the sweep didn't come by yet.
"""
import asyncio
import logging
from datetime import timedelta

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.Queue import Queue
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Roles import safe_name
from classes.safety import Alerts
from classes.safety.Background import queued
from classes.staffmode import ApproverGuards, Sessions, Settings, Setup
from classes.staffmode.Sessions import length, log, now, quoted
from classes.staffmode.Settings import StaffModeError
from classes.templating import fit
from database.database import StaffModeSessions
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.StaffModeTransactions import ACTIVE, APPROVED, DENIED, ENDED, PENDING, REVOKED, \
	StaffModeTransactions

PATIENCE = timedelta(minutes=15)
MAX_DMS = 25
SILENT = discord.AllowedMentions.none()

# Set when the cog starts: a DM can only be edited through the bot itself.
_client: discord.Client | None = None


def register(client: discord.Client) -> None :
	global _client
	_client = client


# == Who may answer ==

def cant_approve(guild: discord.Guild, member: discord.Member | None) -> str | None :
	"""Why this person isn't an approver now, or None if they are. Without looking at a request."""
	if member is None or member.guild.id != guild.id or member.bot :
		return "You aren't in that server."
	if member.id == guild.owner_id :
		return None
	if member.is_timed_out() or AntiNukeTransactions().quarantined(guild.id, member.id) is not None :
		return "You can't do that while you are timed out, or while anti-nuke has your roles."
	return ApproverGuards.why_not(member)


def refusal(guild: discord.Guild, member: discord.Member | None, row: StaffModeSessions) -> str | None :
	"""Why this person can't answer this request, or None."""
	if member is not None and member.id == row.member_id :
		return "You can't answer your own request. Someone else has to."
	return cant_approve(guild, member)


async def people(guild: discord.Guild, row: StaffModeSessions) -> list[discord.Member] :
	"""Everyone who can answer it, the owner first."""
	owner = await Alerts.owner_of(guild)
	found = {owner.id : owner} if owner else {}
	named, by_role = [guild.get_member(user_id) for user_id in sorted(Settings.approvers(guild.id))], ApproverGuards.role(guild)
	for member in [*named, *(by_role.members if by_role else ())] :
		if member is not None and len(found) < MAX_DMS and refusal(guild, member, row) is None :
			found[member.id] = member
	found.pop(row.member_id, None)
	return list(found.values())


# == Asking ==

async def request(member: discord.Member, minutes: int, reason: str) -> str :
	"""A new request: starts at once, or goes to the approvers. Raises StaffModeError."""
	row = Sessions.ask(member, minutes, reason)
	if not Settings.needs_approval(member.guild.id) :
		return await Sessions.begin(member.guild, row)
	return await _send(member.guild, row)


async def request_extension(member: discord.Member, minutes: int, reason: str) -> str :
	"""More time for a session that runs. Needs approval again if the server wants approval."""
	guild, reason = member.guild, Sessions.check_reason(reason)
	session = Sessions.running(guild.id).get(member.id)
	if session is None :
		raise StaffModeError("You aren't in staff mode.")
	if why := Sessions.problem(member) :
		raise StaffModeError(why)
	most = timedelta(minutes=Settings.maximum(guild.id))
	if minutes not in Settings.DURATIONS or session.ends_at + timedelta(minutes=minutes) > session.started_at + most :
		raise StaffModeError(f"On this server staff mode can last {length(Settings.maximum(guild.id))} at most, with the time you "
		                     f"add. You can ask for a new one when this one has ended.")
	row = StaffModeTransactions().add(guild.id, member.id, reason, minutes, now(), extends_id=session.id)
	if row is None :
		raise StaffModeError("You already asked for more time. Wait for the answer.")
	log(guild, f"{member.mention} asked for **{length(minutes)}** more staff mode: {quoted(reason)}")
	if not Settings.needs_approval(guild.id) :
		return await Sessions.extend(guild, row)
	return await _send(guild, row)


def describe(guild: discord.Guild, row: StaffModeSessions) -> str :
	"""The question. The server's name is there because a DM doesn't show which server it's about."""
	member = guild.get_member(row.member_id)
	who = f"<@{row.member_id}>" + (f" ({safe_name(str(member))})" if member else "")
	what = f"**{length(row.minutes)}** more staff mode" if row.extends_id else f"staff mode for **{length(row.minutes)}**"
	return (f"🔑 **{safe_name(guild.name)}:** {who} asks for {what}.\n**Reason:** {quoted(row.reason)}\n"
	        f"**It allows:** {Setup.describe_permissions(guild.id)}")


async def _send(guild: discord.Guild, row: StaffModeSessions) -> str :
	"""Sends the question to everyone. If it reaches nobody, the request is denied right away."""
	channel, approvers = Settings.channel(guild), await people(guild, row)
	reached = await asyncio.gather(*(queued(_post(guild, target, row)) for target in [channel, *approvers] if target),
	                               return_exceptions=True)
	if not any(found is True for found in reached) :
		StaffModeTransactions().answer(row.id, DENIED, ended_at=now(), end_reason="nobody could be asked")
		log(guild, f"The request of <@{row.member_id}> was denied: I couldn't reach anyone who can approve it.")
		raise StaffModeError("I couldn't reach anyone who can approve this. Ask the server owner to open their DMs, or to pick "
		                     "a channel for requests with `/staffmode channel`.")
	where = f"in {channel.mention} and by DM" if channel else "by DM"
	return (f"Your request was sent to everyone who can approve it, {where}. If nobody answers "
	        f"{discord.utils.format_dt(row.requested_at + PATIENCE, 'R')}, it's denied. You get a DM with the answer.")


async def _post(guild: discord.Guild, target: discord.abc.Messageable, row: StaffModeSessions) -> bool :
	"""Queued work: one message with the buttons. It's remembered, so it can be changed after the answer."""
	from views.staffmode.ApprovalView import approval_view  # its buttons use this file
	until = discord.utils.format_dt(row.requested_at + PATIENCE, "R")
	try :
		message = await target.send(fit(f"{describe(guild, row)}\nWithout an answer it's denied {until}."),
		                            view=approval_view(row.id), allowed_mentions=SILENT)
	except DISCORD_ERRORS as e :
		logging.info(f"Staff mode: request {row.id} couldn't be sent to {target.id}: {type(e).__name__}")
		return False
	if StaffModeTransactions().add_message(row.id, message.channel.id, message.id) != PENDING :
		await close_messages(guild)  # answered while this was on its way
	return True


# == Answering ==

def is_late(row: StaffModeSessions) -> bool :
	return row.requested_at + PATIENCE <= now()


async def answer(guild: discord.Guild, row_id: int, member: discord.Member | None, approve: bool) -> str :
	"""Someone pressed a button. Everything is checked now. Raises StaffModeError."""
	row = StaffModeTransactions().get(row_id)
	if row is None or row.server_id != guild.id :
		raise StaffModeError("This request no longer exists.")
	if why := refusal(guild, member, row) :
		raise StaffModeError(why)
	if row.status != PENDING :
		raise StaffModeError("This request was answered already.")
	if is_late(row) :
		await _deny(guild, row, None, "nobody answered within 15 minutes")
		raise StaffModeError("Nobody answered within 15 minutes, so this request was denied.")
	try :
		if not approve :
			await _deny(guild, row, member.id, "it was denied")
			return f"You denied the request of <@{row.member_id}>."
		text = await (Sessions.extend if row.extends_id else Sessions.begin)(guild, row, member.id)
		Queue().add(Sessions.tell(guild, row.member_id, f"Your request was approved. {text}"), priority=1)
		return text
	finally :
		await close_messages(guild)


async def _deny(guild: discord.Guild, row: StaffModeSessions, by: int | None, why: str) -> None :
	if not StaffModeTransactions().answer(row.id, DENIED, ended_at=now(), ended_by=by, end_reason=why) :
		raise StaffModeError("This request was answered already.")
	log(guild, f"The request of <@{row.member_id}> for {'more ' if row.extends_id else ''}staff mode was denied"
	           + (f" by <@{by}>." if by else f": {why}."))
	Queue().add(Sessions.tell(guild, row.member_id, f"Your request for {'more ' if row.extends_id else ''}staff mode was denied"
	                                                + ("." if by else f": {why}.")), priority=1)


def withdraw(guild: discord.Guild, member_id: int) -> bool :
	"""The member takes back a request that nobody answered yet."""
	row = StaffModeTransactions().open_row(guild.id, member_id)
	if row is None or row.status != PENDING :
		return False
	if not StaffModeTransactions().answer(row.id, DENIED, ended_at=now(), ended_by=member_id, end_reason="it was withdrawn") :
		return False
	log(guild, f"<@{member_id}> withdrew their request for staff mode.")
	return True


# == Ending ==

async def end(by: discord.Member, member_id: int | None = None) -> str :
	"""/staffmode end: someone's own session, or for an approver or the owner anyone's. A request that is still open is
	closed too. Raises StaffModeError."""
	guild, own = by.guild, member_id in (None, by.id)
	if own :
		if await Sessions.end(guild, by.id, ENDED, "they ended it", by.id) :
			return "Your staff mode has ended."
		if withdraw(guild, by.id) :
			await close_messages(guild)
			return "You withdrew your request."
		raise StaffModeError("You aren't in staff mode, and have no open request.")
	if cant_approve(guild, by) :
		raise StaffModeError("Only the server owner and approvers can end someone else's staff mode.")
	if await Sessions.end(guild, member_id, REVOKED, "it was ended by someone else", by.id) :
		return f"The staff mode of <@{member_id}> has ended."
	row = StaffModeTransactions().open_row(guild.id, member_id)
	if row is None or row.status != PENDING :
		raise StaffModeError(f"<@{member_id}> isn't in staff mode, and has no open request.")
	await _deny(guild, row, by.id, "it was denied")
	await close_messages(guild)
	return f"You denied the request of <@{member_id}>."


async def end_all(by: discord.Member) -> str :
	"""/staffmode endall: every session ends and every request is denied, now. For the owner only."""
	guild = by.guild
	if by.id != guild.owner_id :
		raise StaffModeError("Only the server owner can end everyone's staff mode. To end one, use `/staffmode end`.")
	members = list(Sessions.running(guild.id))
	await asyncio.gather(*(Sessions.end(guild, member_id, REVOKED, "the server owner ended everyone's", by.id)
	                       for member_id in members))
	requests = [row for row in StaffModeTransactions().pending(guild.id) if row.extends_id is None]
	for row in requests :
		try :
			await _deny(guild, row, by.id, "it was denied")
		except StaffModeError :
			pass  # answered just now
	await Sessions.sweep(guild)  # a request that was approved just now, and whoever has the role without a session
	for member_id in list(Sessions.running(guild.id)) :
		await Sessions.end(guild, member_id, REVOKED, "the server owner ended everyone's", by.id)
	await close_messages(guild)
	return (f"Nobody is in staff mode any more. I ended {len(members)} session{'' if len(members) == 1 else 's'} and denied "
	        f"{len(requests)} open request{'' if len(requests) == 1 else 's'}. To keep it that way, use `/staffmode switch`.")


async def sweep(guild: discord.Guild) -> None :
	"""Denies what nobody answered in time, and what can't be granted any more. Changes messages that still have buttons."""
	for row in StaffModeTransactions().pending(guild.id) :
		off = not Settings.is_on(guild.id)
		if is_late(row) or off :
			try :
				await _deny(guild, row, None, "staff mode was switched off" if off else "nobody answered within 15 minutes")
			except StaffModeError :
				pass  # answered just now
	await close_messages(guild)


# == The messages afterwards ==

def _result(row: StaffModeSessions) -> str :
	if row.status in (ACTIVE, APPROVED) or row.approved_by :
		text = f"✅ Approved by <@{row.approved_by}>"
		return text + (f", but {row.end_reason}." if row.end_reason == "it couldn't start" else ".")
	if row.ended_by and row.ended_by != row.member_id :
		return f"❌ Denied by <@{row.ended_by}>."
	return f"❌ Closed: {row.end_reason}."


async def close_messages(guild: discord.Guild) -> None :
	"""Takes the buttons off every request that was answered, and says how."""
	for row in StaffModeTransactions().unfinished_messages(guild.id) :
		text = fit(f"{describe(guild, row)}\n{_result(row)}")
		for channel_id, message_id in StaffModeTransactions().take_messages(row.id) :
			Queue().add(_edit(channel_id, message_id, text), priority=1)


async def _edit(channel_id: int, message_id: int, text: str) -> None :
	if _client is None :
		return
	try :
		message = _client.get_partial_messageable(channel_id).get_partial_message(message_id)
		await message.edit(content=text, view=None, allowed_mentions=SILENT)
	except DISCORD_ERRORS as e :
		logging.info(f"Staff mode: message {message_id} couldn't be changed: {type(e).__name__}")


async def member_of(guild: discord.Guild, user_id: int) -> discord.Member | None :
	"""Who clicked, as a member of that server: in a DM, Discord doesn't say. None if it isn't certain."""
	try :
		return await Sessions.find(guild, user_id)
	except (*DISCORD_ERRORS, SQLAlchemyError) :
		return None
