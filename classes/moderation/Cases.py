"""Cases: warnings, timeouts, kicks and staff notes, numbered per server (section 03, runbook item 03-2).

Every feature that punishes someone goes through one function, which checks, punishes, tells the member, saves the case
and logs it:

    result = await open_case(guild, CaseType.TIMEOUT, member, "Spam", source=CaseSource.AUTOMOD, duration=timedelta(hours=1))

- With `moderator=` it is that person's case. Without one it is automatic, and `source` says what opened it.
- It raises CaseRefused if nothing happened, with a sentence for staff that says why, and CaseNotSaved if the member was
  punished but the case couldn't be saved. Both are CaseErrors. Nothing else that goes wrong stops the punishment: a DM
  that fails, or a server without a log, is in the result.
- An automatic timeout never shortens a longer one: that is a CaseRefused too.
- A new case can reach an escalation step (Escalation.py). open_case() carries that out itself, as a second case; the
  result has it as `escalation`. If the step fails, the first case stands and the log says why.

It talks to Discord, so it belongs in the queue. Which one to call:
- commands, buttons and listeners: `await queue_case(...)`. It waits in the high lane and returns the same result.
- code that already runs in the queue or the fastlane: `await open_case(...)`. Waiting for queue_case() there would block
  the queue: it runs one task at a time.

Reading: member_cases(), find_case(), history_lines() and Escalation.active_points(). A feature with more to show in
/history (automod infractions) adds a section with add_history_section().

A case is deleted 3 years after it was opened, with its earlier reasons and the automod infractions that led to it
(RetentionPolicy.py). Everything that looks up a case can find that it's gone.

There is no ban, here or anywhere in this bot. Reasons are never written to the bot's own log files.
"""
import asyncio
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.analytics import Counters
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.moderation import Escalation, PunishmentDMs
from classes.moderation.PunishmentDMs import DISCORD_ERRORS, DmStatus
from classes.support import Durations
from classes.support.PermissionNotice import humanize_permission
from data.enums.Cases import CASE_LABELS, CaseSource, CaseType, SOURCE_LABELS
from database.database import ModCases
from database.transactions.CaseTransactions import CaseTransactions
from resources.configs.ConfigMapping import ConfigMapping

MAX_REASON = 1000
MAX_EVIDENCE = 1000  # per time it is added
MAX_ALL_EVIDENCE = 3000
# Discord's own limits: a timeout lasts at most 28 days, a reason in the audit log 512 characters.
MIN_TIMEOUT = timedelta(minutes=1)
MAX_TIMEOUT = timedelta(days=28)
MAX_AUDIT_REASON = 512
# How long queue_case() waits for its turn. Discord forgets a command after 15 minutes.
QUEUE_WAIT = 600

BOT_PERMISSIONS = {CaseType.TIMEOUT : "moderate_members", CaseType.KICK : "kick_members"}
NOT_HERE = "They aren't in this server."


class CaseError(Exception) :
	"""A case that couldn't be made or changed as asked. The message is for staff."""


class CaseRefused(CaseError) :
	"""Nothing happened: no punishment, and no case."""


class CaseNotSaved(CaseError) :
	"""The member was punished, but the case couldn't be saved."""


@dataclass
class CaseResult :
	"""A case that was opened, and what staff should know about it."""
	case: ModCases
	dm: DmStatus
	logged: bool
	file_kept: bool = False
	# The case of the escalation step this one reached, or why that step didn't happen.
	escalation: "CaseResult | None" = None
	escalation_problem: str | None = None


# == Opening a case ==

def case_problem(guild: discord.Guild, kind: CaseType, user: discord.abc.User,
                 moderator: discord.Member | None = None) -> str | None :
	"""Why this case can't be made, or None. Without a moderator only the bot's own limits count."""
	me = guild.me
	if user.id == me.id :
		return "I can't open a case about myself."
	if user.id == guild.owner_id :
		return "The server owner can't get a case."
	if moderator is not None and user.id == moderator.id :
		return "You can't open a case about yourself."
	if not isinstance(user, discord.Member) :
		return None if kind == CaseType.NOTE else NOT_HERE
	if moderator is not None and moderator.id != guild.owner_id and user.top_role >= moderator.top_role :
		return "Their highest role isn't below yours, so you can't open a case about them."
	if kind not in BOT_PERMISSIONS :
		return None
	needed = BOT_PERMISSIONS[kind]
	if not getattr(me.guild_permissions, needed) :
		return f"I need the **{humanize_permission(needed)}** permission for that."
	if user.top_role >= me.top_role :
		return "Their highest role isn't below mine, so Discord won't let me do that. Move my role up in the role list."
	if kind == CaseType.TIMEOUT and user.guild_permissions.administrator :
		return "Discord doesn't allow timeouts for members with the Administrator permission."
	return None


def _setup_problem(guild_id: int, kind: CaseType, user: discord.abc.User, source: CaseSource, reason: str | None,
                   duration: timedelta | None) -> str | None :
	"""The other reasons to refuse: the server's own settings and the length of a timeout."""
	if reason is None and kind == CaseType.NOTE :
		return "The note is empty."
	if reason is None and source == CaseSource.STAFF \
			and ConfigData().get_toggle(guild_id, ConfigMapping.CASE_REASON_REQUIRED) :
		return "This server wants a reason with every case. Fill in `reason`."
	if kind != CaseType.TIMEOUT :
		return None
	if not MIN_TIMEOUT <= duration <= MAX_TIMEOUT :
		return "A timeout lasts between 1 minute and 28 days."
	current = user.timed_out_until
	if source != CaseSource.STAFF and current is not None and current >= discord.utils.utcnow() + duration :
		return f"They are already timed out for longer, until {discord.utils.format_dt(current, 'f')}."
	return None


async def open_case(guild: discord.Guild, kind: CaseType, user: discord.Member | discord.User, reason: str | None = None,
                    *, moderator: discord.Member | None = None, source: CaseSource = CaseSource.STAFF,
                    duration: timedelta | None = None, evidence: str | None = None,
                    file: tuple[str, bytes] | None = None, tell: bool = True) -> CaseResult :
	"""Punishes the member and saves the case. See the top of this file. `file` (name, content) is kept in the
	moderation log only; the case names it. `tell=False`: no DM, for many members at once, such as in a raid."""
	if (moderator is None) == (source == CaseSource.STAFF) :
		raise ValueError("A staff case needs a moderator, and an automatic one a source")
	if (duration is None) == (kind == CaseType.TIMEOUT) :
		raise ValueError("A timeout has a duration, and nothing else does")
	reason = (reason or "").strip()[:MAX_REASON] or None
	problem = case_problem(guild, kind, user, moderator) or _setup_problem(guild.id, kind, user, source, reason, duration)
	if problem :
		raise CaseRefused(problem)

	until = discord.utils.utcnow() + duration if duration else None
	columns = {
		"type"         : kind, "source" : source, "member_id" : user.id, "reason" : reason,
		"moderator_id" : moderator.id if moderator else None, "evidence" : (evidence or "").strip()[:MAX_EVIDENCE] or None,
		"duration"     : int(duration.total_seconds()) if duration else None,
	}
	audit_reason = f"{f'{moderator} ({moderator.id})' if moderator else SOURCE_LABELS[source]}: {reason or 'no reason given'}"
	dm = DmStatus.OFF
	if kind == CaseType.KICK :
		# First, because the bot can't reach someone it no longer shares a server with.
		dm, message = await PunishmentDMs.send(guild, kind, user, reason) if tell else (dm, None)
		try :
			await _punish(kind, user, None, audit_reason)
		except CaseRefused :
			await PunishmentDMs.withdraw(message)
			raise
	elif kind == CaseType.TIMEOUT :
		user = await _punish(kind, user, until, audit_reason)
	case = _save(guild.id, kind, columns)
	Counters.bump(guild.id, Counters.Metric.CASES)
	if kind != CaseType.KICK and tell :
		dm, _ = await PunishmentDMs.send(guild, kind, user, reason, duration, until)

	logged = LogRouter.post(guild, LogCategory.MODERATION, entries.case_opened(case, file))
	result = CaseResult(case, dm, logged, file_kept=_keep_file(case, file, logged))
	await _escalate(guild, user, result)
	return result


async def _escalate(guild: discord.Guild, member: discord.Member, result: CaseResult) -> None :
	"""Carries out the step the new case reached, if any. Never raises: the case itself stands."""
	case = result.case
	if case.type in (CaseType.NOTE, CaseType.KICK) or case.source == CaseSource.ESCALATION :
		return  # after a kick there is nobody left to punish
	try :
		step = Escalation.step_reached(case)
	except SQLAlchemyError as e :
		logging.error(f"The escalation steps of {guild.id} can't be read: {type(e).__name__}")
		result.escalation_problem = "I couldn't check the escalation steps."
		return
	if step is None :
		return
	try :
		result.escalation = await open_case(
			guild, CaseType(step.action), member, f"Reached {step.points} points", source=CaseSource.ESCALATION,
			duration=timedelta(seconds=step.duration) if step.duration else None)
	except CaseError as e :
		result.escalation_problem = f"They reached {step.points} points, but the {step.action} for that didn't happen: {e}"
		LogRouter.post(guild, LogCategory.MODERATION, entries.escalation_failed(member.id, step.points, step.action, str(e)))


async def _punish(kind: CaseType, member: discord.Member, until: datetime | None, audit_reason: str) -> discord.Member :
	"""Times out or kicks. Returns the member as they are now. Raises CaseRefused if Discord didn't do it."""
	audit_reason = audit_reason[:MAX_AUDIT_REASON]
	try :
		if kind == CaseType.TIMEOUT :
			return await member.edit(timed_out_until=until, reason=audit_reason) or member
		await member.kick(reason=audit_reason)
		return member
	except discord.NotFound :
		raise CaseRefused(NOT_HERE) from None
	except discord.Forbidden :
		raise CaseRefused(f"Discord didn't let me do that. Check that I have the "
		                  f"**{humanize_permission(BOT_PERMISSIONS[kind])}** permission and that my role is above theirs."
		                  ) from None
	except DISCORD_ERRORS as e :
		logging.warning(f"A {kind} of {member.id} in {member.guild.id} failed: {type(e).__name__}")
		raise CaseRefused("Discord didn't confirm it, so there is no case. Check the member and try again.") from None


def _save(guild_id: int, kind: CaseType, columns: dict) -> ModCases :
	try :
		return CaseTransactions().add(guild_id, **columns)
	except SQLAlchemyError as e :
		# Only the kind of error: the full text quotes the reason.
		logging.error(f"A {kind} case of {columns['member_id']} in {guild_id} could not be saved: {type(e).__name__}")
	if kind in BOT_PERMISSIONS :
		raise CaseNotSaved(f"The {kind} went through, but I couldn't save the case, so it has no number and isn't in "
		                   f"their history. Add a note about it later.")
	raise CaseRefused(f"I couldn't save the {'note' if kind == CaseType.NOTE else 'warning'}, so nothing was sent. "
	                  f"Try again later.")


def _keep_file(case: ModCases, file: tuple[str, bytes] | None, logged: bool) -> bool :
	"""Notes on the case that its file is in the log. True if there is such a file."""
	if file is None or not logged :
		return False
	line = f"{entries.one_line(file[0])} (in the moderation log)"
	try :
		CaseTransactions().add_evidence(case.id, line)
	except SQLAlchemyError as e :
		logging.error(f"The evidence of case {case.id} could not be saved: {type(e).__name__}")
		return False
	case.evidence = f"{case.evidence}\n{line}" if case.evidence else line
	return True


# == Through the queue ==

class _Queued :
	"""A case waiting in the queue."""

	# The queue logs the arguments of a task that fails; the reason in here stays out of that.

	def __init__(self, args: tuple, options: dict) :
		self.args = args
		self.options = options
		self.done: asyncio.Future[CaseResult] = asyncio.get_running_loop().create_future()
		self.started = False
		self.dropped = False

	async def run(self) -> None :
		if self.dropped :
			return
		self.started = True
		try :
			self.done.set_result(await open_case(*self.args, **self.options))
		except Exception as e :
			self.done.set_exception(e)  # raised where queue_case() was called
		finally :
			if not self.done.done() :  # cancelled by the queue's time limit
				self.done.set_exception(CaseRefused("Discord took too long. Check whether the member was punished."))


async def queue_case(*args, **options) -> CaseResult :
	"""open_case() through the queue's high lane, for when someone is waiting. Never call it from a queued task."""
	queued = _Queued(args, options)
	Queue().add(queued.run(), priority=2)
	await asyncio.wait({queued.done}, timeout=QUEUE_WAIT)
	if not queued.started :
		queued.dropped = True
		raise CaseRefused("I'm too busy right now, so nothing was done. Try again later.")
	return await queued.done


# == Reading cases ==

def find_case(guild_id: int, number: int) -> ModCases | None :
	return CaseTransactions().get(guild_id, number)


def member_cases(guild_id: int | None, member_id: int, since: datetime | None = None) -> list[ModCases] :
	"""A member's cases on a server, newest first; optionally only the ones after a moment. None: on every server."""
	return CaseTransactions().for_member(member_id, guild_id, since)


# Title -> lines for one member, for what other features know about them.
HistorySection = Callable[[discord.Guild, discord.abc.User], list[str]]
_history_sections: dict[str, HistorySection] = {}


def add_history_section(title: str, lines: HistorySection) -> None :
	"""Adds a section under the cases in /history. A member without lines doesn't get the section. Adding a title
	again replaces it, so reloading a cog is safe."""
	_history_sections[title] = lines


def case_line(case: ModCases) -> str :
	"""A case on one line, for lists."""
	length = f" ({Durations.describe(case.duration)})" if case.duration else ""
	reason = entries.plain(case.reason or "no reason given", 150)
	return f"**#{case.number}** {CASE_LABELS[case.type]}{length} {discord.utils.format_dt(case.created_at, 'd')}: {reason}"


def case_lines(case: ModCases) -> list[str] :
	"""Everything about a case, with its earlier reasons."""
	lines = [f"## {CASE_LABELS[case.type]} · case #{case.number}", *entries.case_facts(case),
	         f"**When:** {discord.utils.format_dt(case.created_at, 'f')}"]
	edits = CaseTransactions().edits(case.id)
	if edits :
		lines.append("### Earlier reasons")
		lines += [f"- Until {discord.utils.format_dt(edit.edited_at, 'f')}, changed by <@{edit.editor_id}>: "
		          f"{entries.plain(edit.old_reason or 'no reason given', 300)}" for edit in reversed(edits)]
	return lines


def history_lines(guild: discord.Guild, user: discord.abc.User, standing: Iterable[str] = ()) -> list[str] :
	"""A member's cases and the other features' sections, for /history. `standing` goes above the cases."""
	cases = member_cases(guild.id, user.id)
	lines = [f"## History of {user.mention} (`{user.id}`)",
	         f"**Points:** {Escalation.active_points(guild.id, user.id)} (from the last {Escalation.EXPIRES.days} days)",
	         *standing, *(["### Cases"] if standing else []),
	         *([case_line(case) for case in cases] or ["No cases."])]
	for title, section in _history_sections.items() :
		try :
			found = section(guild, user)
		except Exception as e :
			logging.error(f"The history section {title} failed for {guild.id}: {type(e).__name__}", exc_info=True)
			found = ["This couldn't be read right now."]
		if found :
			lines += [f"### {title}", *found]
	return lines


# == Changing a case ==

def _own_case_problem(by: discord.Member, case: ModCases) -> bool :
	return case.member_id == by.id and by.id != by.guild.owner_id


def _case_to_change(by: discord.Member, number: int) -> ModCases :
	case = find_case(by.guild.id, number)
	if case is None :
		raise CaseRefused(f"There is no case #{number}.")
	if _own_case_problem(by, case) :
		raise CaseRefused("You can't change a case about yourself.")
	return case


def edit_case(by: discord.Member, number: int, reason: str | None = None, evidence: str | None = None,
              file: tuple[str, bytes] | None = None) -> str :
	"""Changes the reason (the old one is kept) or adds evidence, and logs it. Returns the reply for staff."""
	case = _case_to_change(by, number)
	reason, evidence = (reason or "").strip()[:MAX_REASON], (evidence or "").strip()[:MAX_EVIDENCE]
	old_reason = case.reason
	if reason == (old_reason or "") :
		reason = ""
	if not reason and not evidence and file is None :
		raise CaseRefused("Nothing to change. Fill in a new `reason`, `evidence` or `file`.")
	if len(case.evidence or "") + len(evidence) > MAX_ALL_EVIDENCE :
		raise CaseRefused("This case can't hold more evidence. Put the rest in a new note.")
	saved = (not reason or CaseTransactions().set_reason(case.id, by.id, reason)) \
	        and (not evidence or CaseTransactions().add_evidence(case.id, evidence))
	if not saved :
		raise CaseRefused(f"There is no case #{number}.")
	logged = LogRouter.post(by.guild, LogCategory.MODERATION,
	                        entries.case_edited(case, by, old_reason, reason, evidence, file))
	text = f"Case #{number} is updated." if reason or evidence else ""
	if file is not None :
		text += (" The file is in the moderation log." if _keep_file(case, file, logged) else
		         " The file wasn't kept: it goes to the moderation log, and this server has none.")
	return text.strip()


def delete_case(by: discord.Member, number: int) -> str :
	"""Deletes the case for good, with its earlier reasons, and logs that. Returns the reply for staff."""
	case = _case_to_change(by, number)
	if not CaseTransactions().delete(by.guild.id, number) :
		raise CaseRefused(f"There is no case #{number}.")
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.case_deleted(case, by))
	return f"Case #{number} is deleted."
