"""What this bot stores about members, for /gdpr data and /gdpr removal. How to add something: classes/gdpr/Registry.py.

Rows that others still need (a post's state, a kept-alive thread) stay without the member: their ID becomes 0.

What belongs to audit logs, warnings and community enforcement stays after a removal, with the member in it, until its own
period ends (classes/support/RetentionPolicy.py): cases, automod infractions, staff mode sessions and who decided on them,
permission changes, who had a channel deleted, and roles taken by anti-nuke. Their records are `kept`.
"""
import json
import re
import zlib
from datetime import datetime, timezone

from sqlalchemy import delete, func, insert, or_, select, update

from classes.automod import Infractions
from classes.boosts import CustomRoles
from classes.engagement import Starboard
from classes.gdpr.Registry import Record, WarnFirst, register
from classes.kernel.ConfigData import ConfigData
from classes.tickets import TranscriptDeletion, TranscriptErasure, TranscriptMarks
from classes.utility import Afk
from data.enums.AutoMod import DONE_LABELS
from data.enums.Cases import CaseType
from database.database import AfkStatus, AntiNukeQuarantine, AntiNukeTrusted, Boosts, ChannelSnapshots, \
	Config, CountingChannels, Feeds, ForumSolveCredits, ForumThreads, GdprRemovals, KeepAlive, \
	LockdownSnapshots, ModCaseEdits, ModCases, ModmailBlocks, PermissionChanges, PermissionTemplates, \
	RolePanels, RoleSyncPairs, SavedEmbeds, ScheduledActions, ServerNetworkMembers, ServerNetworks, Servers, \
	Staff, StaffModeApproverGrants, StaffModePendingDeletes, StaffModeSessions, StandingObjections, StarboardEntries, \
	SuggestionVotes, Suggestions, Tags, TicketTranscripts, TicketTypes, Tickets, TranscriptDeletions, TranscriptServers
from database.transactions.AutoModInfractionTransactions import AutoModInfractionTransactions
from database.transactions.DatabaseTransactions import DatabaseTransactions
from database.transactions.GdprTransactions import GdprTransactions
from resources.configs.ConfigMapping import ConfigMapping

NOBODY = 0
# Config keys that hold a list of member IDs.
MEMBER_LISTS = {ConfigMapping.LOG_IGNORED_USERS   : "members left out of the logs",
                ConfigMapping.STAFFMODE_APPROVERS : "members who can approve staff mode"}


def day(moment: datetime | None) -> str :
	if moment is None :
		return "-"
	return f"{moment.astimezone(timezone.utc):%Y-%m-%d %H:%M}"


def _whole(user_id: int) -> re.Pattern :
	"""The ID on its own, not as part of a longer one."""
	return re.compile(rf"(?<!\d){int(user_id)}(?!\d)")


# == Forum posts (02) ==

def _posts(user_id: int) -> list[Record] :
	records = []
	for post in GdprTransactions().rows(select(ForumThreads).where(
			or_(ForumThreads.owner_id == user_id, ForumThreads.solved_by == user_id)).order_by(ForumThreads.created_at)) :
		name = f"Post {post.thread_id} in forum {post.forum_id}"
		if post.owner_id == user_id :
			records.append(Record(
				f"{name}: yours, followed since {day(post.created_at)}, last activity {day(post.last_activity_at)}, "
				f"solved {day(post.solved_at)}, closed {day(post.closed_at)}, deleted {day(post.deleted_at)}", post.server_id))
		if post.solved_by == user_id :
			records.append(Record(f"{name}: you marked it solved on {day(post.solved_at)}", post.server_id))
	return records


def _erase_posts(user_id: int) -> int :
	# The row stays: without it, a post that was closed on purpose would be opened again.
	return GdprTransactions().apply(
		update(ForumThreads).where(ForumThreads.owner_id == user_id).values(owner_id=NOBODY),
		update(ForumThreads).where(ForumThreads.solved_by == user_id).values(solved_by=None))


register("Forum posts", _posts, _erase_posts, tables=("forum_threads",),
         on_removal="I no longer know which posts are yours, so you can't use the buttons on them. What I know about a post is "
                    "deleted 180 days after the post is. The posts themselves stay on Discord.")


def _credits(user_id: int) -> list[Record] :
	records = []
	for row in GdprTransactions().rows(select(ForumSolveCredits).where(
			or_(ForumSolveCredits.helper_id == user_id, ForumSolveCredits.credited_by == user_id)).order_by(
		ForumSolveCredits.created_at)) :
		if row.helper_id == user_id :
			records.append(Record(f"Post {row.thread_id}: you helped solve it, {day(row.created_at)}", row.server_id))
		if row.credited_by == user_id :
			records.append(Record(f"Post {row.thread_id}: you credited a helper, {day(row.created_at)}", row.server_id))
	return records


def _erase_credits(user_id: int) -> int :
	return GdprTransactions().apply(
		delete(ForumSolveCredits).where(ForumSolveCredits.helper_id == user_id),
		update(ForumSolveCredits).where(ForumSolveCredits.credited_by == user_id).values(credited_by=NOBODY))


register("Solve credits", _credits, _erase_credits, tables=("forum_solve_credits",),
         on_removal="Your credits for helping are deleted.")


def _kept_alive(user_id: int) -> list[Record] :
	return [Record(f"You had {'channel' if row.is_channel else 'thread'} {row.target_id} kept open, {day(row.created_at)}",
	               row.server_id)
	        for row in GdprTransactions().rows(select(KeepAlive).where(KeepAlive.added_by == user_id))]


register("Threads you had kept open", _kept_alive, lambda user_id : GdprTransactions().apply(
	update(KeepAlive).where(KeepAlive.added_by == user_id).values(added_by=NOBODY)), tables=("keep_alive",),
         on_removal="The threads stay open, without your name on it.")


# == Timed actions (01) ==

def _actions(user_id: int) -> list[ScheduledActions] :
	whole = _whole(user_id)
	rows = GdprTransactions().rows(select(ScheduledActions).where(
		or_(ScheduledActions.target_id == user_id, ScheduledActions.details.contains(str(user_id)))))
	return [row for row in rows if row.target_id == user_id or whole.search(row.details or "")]


def _erase_actions(user_id: int) -> int :
	"""An action about the member runs now instead of later, and its row goes with it. Deleting it would make what it
	was going to end, such as a temporary role, permanent."""
	whole, changes = _whole(user_id), []
	for row in _actions(user_id) :
		values = {"details" : whole.sub(str(NOBODY), row.details) if row.details else None}
		if row.target_id == user_id :
			values["run_at"] = func.now()
		changes.append(update(ScheduledActions).where(ScheduledActions.id == row.id).values(**values))
	return GdprTransactions().apply(*changes)


register("Timed actions", lambda user_id : [
	Record(f"{row.kind}, due {day(row.run_at)}", row.server_id) for row in _actions(user_id)],
         _erase_actions, tables=("scheduled_actions",),
         on_removal="Anything temporary about you, such as a temporary role, ends then.")


# == Settings (04) ==

def _lists(user_id: int) -> list[Config] :
	whole = _whole(user_id)
	rows = GdprTransactions().rows(select(Config).where(
		func.upper(Config.key).in_([str(key) for key in MEMBER_LISTS]), Config.value.contains(str(user_id))))
	return [row for row in rows if whole.search(row.value)]


def _erase_lists(user_id: int) -> int :
	changes, servers = [], set()
	for row in _lists(user_id) :
		left = [part for part in row.value.split(",") if part.strip() and part.strip() != str(user_id)]
		matching = Config.id == row.id
		changes.append(update(Config).where(matching).values(value=",".join(left)) if left
		               else delete(Config).where(matching))
		servers.add(row.guild)
	count = GdprTransactions().apply(*changes)
	for server_id in servers :
		ConfigData().load_guild(server_id)
	return count


register("Server settings that name you", lambda user_id : [
	Record(f"You are on the list of {MEMBER_LISTS[ConfigMapping(row.key.upper())]}", row.guild)
	for row in _lists(user_id)], _erase_lists, tables=("config",),
         on_removal="You are taken off these lists. A server that left you out of its logs then logs you like anyone else, "
                    "and you can no longer approve staff mode there.")


# == Cases (03) ==
# They stay after a removal, until 3 years after they were opened (classes/support/RetentionPolicy.py). A staff note's
# text isn't shown.

def _cases(user_id: int) -> list[Record] :
	records = []
	for case in GdprTransactions().rows(select(ModCases).where(
			or_(ModCases.member_id == user_id, ModCases.moderator_id == user_id)).order_by(ModCases.id)) :
		name = f"Case {case.number}, {case.type}, {day(case.created_at)}"
		if case.member_id == user_id :
			text = "ask the server's staff what it says" if case.type == CaseType.NOTE else case.reason or "no reason given"
			records.append(Record(f"{name}, about you: {text}", case.server_id))
		if case.moderator_id == user_id :
			records.append(Record(f"{name}: you opened it", case.server_id))
	with DatabaseTransactions().createsession() as session :
		for edited_at, number, server_id in session.execute(
				select(ModCaseEdits.edited_at, ModCases.number, ModCases.server_id)
				.join(ModCases, ModCases.id == ModCaseEdits.case_id)
				.where(ModCaseEdits.editor_id == user_id).order_by(ModCaseEdits.id)) :
			records.append(Record(f"Case {number}: you changed its reason, {day(edited_at)}", server_id))
	return records


register("Moderation cases", _cases, None, tables=("mod_cases", "mod_case_edits"),
         on_removal="They stay, so that the server keeps its record of warnings and punishments. A case is deleted 3 years "
                    "after it was opened. Ask the server's staff about them.")


# == Automod infractions (03) ==
# As with cases, a removal leaves these. Each server's own period deletes them, or the end of the case they led to.

def _automod(user_id: int) -> list[Record] :
	return [Record(f"{day(row.created_at)}: {Infractions.rule_label(row.rule_type)} in channel {row.channel_id}, "
	               f"{DONE_LABELS.get(row.action, row.action)}", row.server_id)
	        for row in AutoModInfractionTransactions().for_member(user_id)]


register("Automod rules you broke", _automod, None, tables=("automod_infractions",),
         on_removal="They stay, so that the server can see patterns, until the server's own period is over: a year by "
                    "default and at most two. One that led to a case is deleted together with that case, 3 years after the "
                    "case was opened. What you wrote is never stored.")


# == AFK (13) ==

def _away(user_id: int) -> list[AfkStatus] :
	return GdprTransactions().rows(select(AfkStatus).where(AfkStatus.user_id == user_id))


def _erase_away(user_id: int) -> int :
	servers = [row.server_id for row in _away(user_id)]
	count = GdprTransactions().apply(delete(AfkStatus).where(AfkStatus.user_id == user_id))
	for server_id in servers :
		Afk.forget(server_id, user_id)  # it's in memory too
	return count


register("AFK status", lambda user_id : [
	Record(f"Away since {day(row.since)}: {row.message or 'no message'}. {len(json.loads(row.missed))} missed mention(s)",
	       row.server_id) for row in _away(user_id)], _erase_away, tables=("afk_status",),
         on_removal="You're no longer AFK then. Without a removal it ends when you're back, or 30 days after you set it.")


# == Boosts (16) ==

def _boosts(user_id: int) -> list[Record] :
	return [Record(f"You boosted this server from {day(row.started_at)} " + (
		"and still do" if row.ended_at is None else f"to {day(row.ended_at)}{', when you left' if row.left_at else ''}"),
	               row.server_id, kept=row.ended_at is None)
	        for row in GdprTransactions().rows(select(Boosts).where(Boosts.member_id == user_id).order_by(Boosts.started_at))]


# A boost that is still going stays: the hourly comparison would write it back.
register("Server boosts", _boosts, lambda user_id : GdprTransactions().apply(
	delete(Boosts).where(Boosts.member_id == user_id, Boosts.ended_at.is_not(None))), tables=("boosts",),
         on_removal="Boosts that have ended are deleted. While you boost a server, I need to know that for the booster "
                    "perks. That goes 90 days after you stop.")


register("Your booster role", lambda user_id : [
	Record(f"Role {row.role_id} is yours: made {day(row.created_at)}, last changed {day(row.updated_at)}", row.server_id)
	for row in CustomRoles.rows_of(user_id)], CustomRoles.forget_member, tables=("booster_roles",),
         on_removal="The role itself is deleted too. While you boost, you can make a new one if the server still allows that.")
# == Tickets (07) ==
# Proposed for the GDPR review: closed tickets are deleted on request, an open one stays until it closes.

def _tickets(user_id: int) -> list[Record] :
	records = []
	with DatabaseTransactions().createsession() as session :
		rows = session.execute(select(Tickets, TicketTypes.name).join(TicketTypes, TicketTypes.id == Tickets.type_id, isouter=True)
		                       .where(or_(Tickets.opener_id == user_id, Tickets.claimed_by == user_id,
		                                  Tickets.closed_by == user_id)).order_by(Tickets.id)).all()
	for ticket, kind in rows :
		name = f"Ticket {ticket.number}{f', {kind}' if kind else ''}"
		if ticket.opener_id == user_id :
			records.append(Record(
				f"{name}: yours ({ticket.source}), thread {ticket.thread_id}, opened {day(ticket.opened_at)}, last activity "
				f"{day(ticket.last_activity_at)}, closed {day(ticket.closed_at)}, reason: {ticket.close_reason or '-'}",
				ticket.server_id, kept=ticket.closed_at is None))
		if ticket.claimed_by == user_id :
			records.append(Record(f"{name}: you handled it", ticket.server_id))
		if ticket.closed_by == user_id and ticket.opener_id != user_id :
			records.append(Record(f"{name}: you closed it, {day(ticket.closed_at)}", ticket.server_id))
	return records


def _erase_tickets(user_id: int) -> int :
	return GdprTransactions().apply(
		delete(Tickets).where(Tickets.opener_id == user_id, Tickets.closed_at.is_not(None)),
		update(Tickets).where(Tickets.claimed_by == user_id).values(claimed_by=None),
		update(Tickets).where(Tickets.closed_by == user_id).values(closed_by=None))


register("Tickets", _tickets, _erase_tickets, tables=("tickets",),
         on_removal="The records of your closed tickets are deleted, and your name is taken off tickets you handled. A ticket "
                    "that is still open needs its record; that goes 90 days after it closes. The threads themselves are on "
                    "Discord: ask the server's staff about them.")


# Transcripts wait for the GDPR review themselves (classes/gdpr/Pending.py), so until then there are none.

def _transcripts(user_id: int) -> list[Record] :
	rows = GdprTransactions().rows(select(TicketTranscripts).where(
		or_(TicketTranscripts.opener_id == user_id, TicketTranscripts.decided_by == user_id,
		    TicketTranscripts.marked_by == user_id)).order_by(TicketTranscripts.id))
	records = []
	for row in rows :
		if row.opener_id == user_id :
			reason = row.decision if row.decision in TranscriptErasure.REASONS else None
			kept = f". The server needs it, because {TranscriptErasure.why(row, reason)}" if reason else ""
			if marked := TranscriptMarks.reason_of(row) :
				kept += (f". Staff marked it on {day(row.marked_at)}, to keep it until {day(TranscriptMarks.marked_until(row))} at most "
				         f"(only while the server has premium). Their reason: {marked}")
			records.append(Record(f"Transcript of ticket {row.ticket_number}, {row.type_name}: made {day(row.created_at)}, stored "
			                      f"until {day(row.expires_at)}{kept}", row.server_id, kept=reason is not None))
		if row.decided_by == user_id :
			records.append(Record(f"Transcript of ticket {row.ticket_number}: you decided whether to keep it", row.server_id))
		if row.marked_by == user_id :
			records.append(Record(f"Transcript of ticket {row.ticket_number}: you marked it to be kept longer, {day(row.marked_at)}",
			                      row.server_id))
	return records


register("Ticket transcripts", _transcripts, TranscriptErasure.erase, tables=("ticket_transcripts",),
         on_removal="Each server is told first, and can keep one that it needs as evidence or for a dispute. The others are "
                    "deleted. You get a message about what was kept and why. A mark by staff to keep one longer isn't enough "
                    "then. Your name is taken off transcripts that you marked or decided about.",
         warn_first=WarnFirst(TranscriptErasure.asked, TranscriptErasure.cancelled, TranscriptErasure.summary, TranscriptErasure.tell))


# Who deleted a transcript is a moderation record, so it stays after a removal. Nothing in it says whose ticket it was.

def _deleted_transcripts(user_id: int) -> list[Record] :
	return [Record(f"{day(row.deleted_at)}: you deleted {'the images in the transcript' if row.images_only else 'the transcript'} of "
	               f"ticket {row.ticket_number}. Reason: {TranscriptDeletion.reason_of(row) or '-'}", row.server_id, kept=True)
	        for row in GdprTransactions().rows(select(TranscriptDeletions).where(
			TranscriptDeletions.deleted_by == user_id).order_by(TranscriptDeletions.id))]


register("Ticket transcripts you deleted", _deleted_transcripts, None, tables=("transcript_deletions",),
         on_removal="They stay, so that the server can see who deleted what and why. Each one is deleted a year after that.")

register("Terms you accepted for a server", lambda user_id : [
	Record(f"{day(row.accepted_at)}: you accepted the terms for storing ticket transcripts, version {row.terms_version}",
	       row.server_id, kept=True)
	for row in GdprTransactions().rows(select(TranscriptServers).where(TranscriptServers.accepted_by == user_id))], None,
         tables=("transcript_servers",),
         on_removal="It stays, to show who agreed for the server. It goes when someone else accepts the terms there, or 30 days "
                    "after the bot leaves the server.")


# Blocks have no end date yet; proposed for the GDPR review: kept until staff lift them.

def _modmail_blocks(user_id: int) -> list[Record] :
	with DatabaseTransactions().createsession() as session :
		rows = session.scalars(select(ModmailBlocks).where(
			or_(ModmailBlocks.user_id == user_id, ModmailBlocks.blocked_by == user_id)).order_by(ModmailBlocks.id)).all()
	return [Record(f"{day(row.created_at)}: you can't message the staff through me. Reason: {row.reason}", row.server_id, kept=True)
	        if row.user_id == user_id else Record(f"{day(row.created_at)}: you blocked a member from modmail", row.server_id)
	        for row in rows]


def _erase_modmail_blocks(user_id: int) -> int :
	return GdprTransactions().apply(update(ModmailBlocks).where(ModmailBlocks.blocked_by == user_id).values(blocked_by=None))


register("Modmail blocks", _modmail_blocks, _erase_modmail_blocks, tables=("modmail_blocks",),
         on_removal="A block stays until the server's staff lift it, or it wouldn't stop anyone. Your name is taken off blocks "
                    "that you placed.")


# == Permission changes and channel snapshots (14, 11) ==

def _permission_changes(user_id: int) -> list[PermissionChanges] :
	whole = _whole(user_id)
	rows = GdprTransactions().rows(select(PermissionChanges).where(
		or_(PermissionChanges.run_by == user_id, PermissionChanges.summary.contains(str(user_id)))).order_by(
		PermissionChanges.created_at))
	return [row for row in rows if row.run_by == user_id or whole.search(row.summary)]


register("Permission changes", lambda user_id : [
	Record(f"{day(row.created_at)}, " + (f"run by you: {row.summary}" if row.run_by == user_id
	                                     else "run by staff: a change that names you"), row.server_id, kept=True)
	for row in _permission_changes(user_id)], None, tables=("permission_changes",),
         on_removal="They stay, so that the server can see who changed what. Each one is deleted 7 days after the change.")


def _snapshots(user_id: int) -> list[Record] :
	records, needle = [], str(user_id)
	with DatabaseTransactions().createsession() as session :
		# In small batches: a snapshot of a big server is large.
		for row in session.scalars(select(ChannelSnapshots).order_by(ChannelSnapshots.id).execution_options(yield_per=20)) :
			raw = zlib.decompress(row.data).decode("utf-8")
			if needle not in raw :
				continue
			channels = sum(any(o["type"] == 1 and str(o["id"]) == needle for o in channel["overrides"])
			               for channel in json.loads(raw)["channels"])
			if channels :
				records.append(Record(f"Copy of {day(row.taken_at)}: {channels} channel(s) with permissions set for you",
				                      row.server_id))
	return records


register("Channel backups", _snapshots, None, tables=("channel_snapshots",),
         on_removal="They are deleted after 7 days by themselves. New ones only name you while a channel on Discord has "
                    "permissions set for you.")


# == Anti-nuke (03) ==

def _trusted(user_id: int) -> list[Record] :
	return [Record(f"You {'are on' if row.user_id == user_id else 'added someone to'} anti-nuke's trusted list, "
	               f"{day(row.added_at)}", row.server_id)
	        for row in GdprTransactions().rows(select(AntiNukeTrusted).where(
			or_(AntiNukeTrusted.user_id == user_id, AntiNukeTrusted.added_by == user_id)).order_by(AntiNukeTrusted.id))]


register("Anti-nuke's trusted list", _trusted, lambda user_id : GdprTransactions().apply(
	delete(AntiNukeTrusted).where(AntiNukeTrusted.user_id == user_id),
	update(AntiNukeTrusted).where(AntiNukeTrusted.added_by == user_id).values(added_by=NOBODY)),
         tables=("antinuke_trusted",),
         on_removal="You are taken off the trusted lists. Where you added someone, only your ID is removed.")

register("Roles taken by anti-nuke", lambda user_id : [
	Record(f"{row.roles.count(',') + 1} role(s) were taken from you, {day(row.created_at)}: {row.reason.replace('_', ' ')}",
	       row.server_id, kept=True) for row in
	GdprTransactions().rows(select(AntiNukeQuarantine).where(AntiNukeQuarantine.member_id == user_id))], None,
         tables=("antinuke_quarantine",),
         on_removal="The list of your roles stays, so that the server's staff can give them back. It is deleted when they do, or 90 "
                    "days after the roles were taken.")


# == Staff mode (17) ==
def _staff_mode(user_id: int) -> list[Record] :
	records = []
	for row in GdprTransactions().rows(select(StaffModeSessions).where(or_(
			StaffModeSessions.member_id == user_id, StaffModeSessions.approved_by == user_id,
			StaffModeSessions.ended_by == user_id)).order_by(StaffModeSessions.id)) :
		if row.member_id == user_id :
			counts = json.loads(row.actions).get("counts", {})
			did = ", ".join(f"{name.replace('_', ' ')}: {count}" for name, count in counts.items())
			records.append(Record(
				f"You asked for staff mode for {row.minutes} minutes on {day(row.requested_at)}: {row.reason}. {row.status}, "
				f"from {day(row.started_at)} to {day(row.ended_at)}" + (f". What you did: {did}" if did else ""),
				row.server_id, kept=True))
		if row.approved_by == user_id :
			records.append(Record(f"Staff mode request {row.id}: you approved it, {day(row.requested_at)}", row.server_id,
			                      kept=True))
		if row.ended_by == user_id and row.member_id != user_id :
			records.append(Record(f"Staff mode request {row.id}: you denied or ended it, {day(row.ended_at)}", row.server_id,
			                      kept=True))
	return records


# A removal ends a session that runs: its timed action is due at once then (_erase_actions).
register("Staff mode", _staff_mode, None, tables=("staff_mode_sessions",),
         on_removal="Your requests stay, and so does your name on requests that you approved, denied or ended, so that the server "
                    "can see who had powerful permissions and why. Each request is deleted a year after it was made. If you are "
                    "in staff mode when your data is deleted, it ends then.")

register("Approving staff mode", lambda user_id : [
	Record("The server owner chose you to approve staff mode" if row.role_id == 0 and row.got_at is None else
	       f"You are an approver of staff mode since {day(row.got_at)}", row.server_id)
	for row in GdprTransactions().rows(select(StaffModeApproverGrants).where(StaffModeApproverGrants.member_id == user_id))],
         lambda user_id : GdprTransactions().apply(
	         delete(StaffModeApproverGrants).where(StaffModeApproverGrants.member_id == user_id)),
         tables=("staff_mode_approver_grants",),
         on_removal="I no longer know since when you are an approver. While you have the approver role on Discord, I note a new "
                    "date.")


def _hidden_channels(user_id: int) -> list[Record] :
	"""Channels they hid in strict mode, and hidden channels that had permissions set for them."""
	records = []
	for row in GdprTransactions().rows(select(StaffModePendingDeletes).where(or_(
			StaffModePendingDeletes.hidden_by == user_id, StaffModePendingDeletes.overrides.contains(str(user_id)))).order_by(
		StaffModePendingDeletes.id)) :
		if row.hidden_by == user_id :
			records.append(Record(f"You had channel {row.channel_id} deleted, {day(row.hidden_at)}", row.server_id, kept=True))
		if any(o["type"] == 1 and str(o["id"]) == str(user_id) for o in json.loads(row.overrides)) :
			records.append(Record(f"Channel {row.channel_id}, waiting to be deleted, had permissions set for you", row.server_id,
			                      kept=True))
	return records


register("Channels waiting to be deleted", _hidden_channels, None, tables=("staff_mode_pending_deletes",),
         on_removal="This stays until the channel is really gone, normally within a day, or until staff keep the channel after all.")


# == Locked channels (03) ==

def _locked_channels(user_id: int) -> list[Record] :
	rows = GdprTransactions().rows(select(LockdownSnapshots).where(LockdownSnapshots.overwrites.contains(str(user_id)))
	                               .order_by(LockdownSnapshots.id))
	return [Record(f"Channel {row.channel_id}, locked since {day(row.created_at)}, had permissions set for you",
	               row.server_id)
	        for row in rows if any(o["type"] == 1 and str(o["id"]) == str(user_id) for o in json.loads(row.overwrites))]


register("Locked channels", _locked_channels, None, tables=("lockdown_snapshots",),
         on_removal="They are deleted when the channels are unlocked and have their own permissions back.")


# == Things staff made ==

def _made(title: str, one: str, model, nobody: int | None = None, name: str = "name") -> None :
	"""Registers a table whose `created_by` says who made a row. The row is the server's and stays; the name goes."""
	register(title, lambda user_id : [
		Record(f"You made the {one} {getattr(row, name)}", row.server_id)
		for row in GdprTransactions().rows(select(model).where(model.created_by == user_id).order_by(model.id))],
	         lambda user_id : GdprTransactions().apply(
		         update(model).where(model.created_by == user_id).values(created_by=nobody)),
	         tables=(model.__tablename__,), on_removal="They stay on the server, without your name.")


_made("Permission templates", "permission template", PermissionTemplates, NOBODY)
_made("Role panels", "role panel", RolePanels, NOBODY, name="title")
_made("Saved embeds", "embed", SavedEmbeds)
_made("Tags", "tag", Tags)
_made("Feeds", "feed", Feeds)


# == Counting (08) ==

register("Counting", lambda user_id : [
	Record(f"You sent the last number that counted in channel {row.channel_id}", row.server_id)
	for row in GdprTransactions().rows(select(CountingChannels).where(CountingChannels.last_counter_id == user_id))],
         lambda user_id : GdprTransactions().apply(update(CountingChannels).where(
	         CountingChannels.last_counter_id == user_id).values(last_counter_id=None)), tables=("counting_channels",),
         on_removal="The count stays, and I no longer know that you sent its last number.")


# == Suggestions (08) ==

def _suggestions(user_id: int) -> list[Record] :
	records = []
	for row in GdprTransactions().rows(select(Suggestions).where(
			or_(Suggestions.author_id == user_id, Suggestions.decided_by == user_id)).order_by(Suggestions.thread_id)) :
		if row.author_id == user_id :
			why = f" on {day(row.decided_at)}, reason: {row.reason or '-'}" if row.decided_at else ""
			records.append(Record(f"Post {row.thread_id} is your suggestion: {row.status}{why}", row.server_id))
		if row.decided_by == user_id :
			records.append(Record(f"Post {row.thread_id}: you decided on it, {day(row.decided_at)}", row.server_id))
	return records


register("Suggestions", _suggestions, lambda user_id : GdprTransactions().apply(
	update(Suggestions).where(Suggestions.author_id == user_id).values(author_id=NOBODY, reason=None),
	update(Suggestions).where(Suggestions.decided_by == user_id).values(decided_by=None)), tables=("suggestions",),
         on_removal="I no longer know which suggestions are yours or which ones you decided on. The posts and messages "
                    "themselves stay on Discord.")


def _votes(user_id: int) -> list[Record] :
	with DatabaseTransactions().createsession() as session :
		return [Record(f"You voted {'for' if up else 'against'} the suggestion in post {thread_id}", server_id)
		        for thread_id, up, server_id in session.execute(
				select(SuggestionVotes.thread_id, SuggestionVotes.up, Suggestions.server_id)
				.join(Suggestions, Suggestions.thread_id == SuggestionVotes.thread_id)
				.where(SuggestionVotes.user_id == user_id).order_by(SuggestionVotes.thread_id))]


register("Votes on suggestions", _votes, lambda user_id : GdprTransactions().apply(
	delete(SuggestionVotes).where(SuggestionVotes.user_id == user_id)), tables=("suggestion_votes",),
         on_removal="Your votes are deleted and no longer count.")


# == Starboard (08) ==

def _erase_stars(user_id: int) -> int :
	"""The copies are on Discord, so a timed action that is due at once takes them down (classes/engagement/Starboard.py)."""
	rows = GdprTransactions().rows(select(StarboardEntries).where(StarboardEntries.author_id == user_id))
	return GdprTransactions().apply(
		*(insert(ScheduledActions).values(server_id=row.server_id, kind=Starboard.REMOVE_KIND, target_id=row.message_id,
		                                  run_at=func.now()) for row in rows),
		update(StarboardEntries).where(StarboardEntries.author_id == user_id).values(author_id=NOBODY))


register("Starboard", lambda user_id : [
	Record(f"Your message {row.message_id} in channel {row.channel_id} is on the starboard, with {row.stars} stars",
	       row.server_id) for row in
	GdprTransactions().rows(select(StarboardEntries).where(StarboardEntries.author_id == user_id))],
         _erase_stars, tables=("starboard_entries",),
         on_removal="The copies of your messages on starboards are deleted. The messages themselves stay on Discord.")


# == The bot itself ==

# A server the bot is in needs its owner, and the hourly update would write it back.
_LEFT = or_(Servers.active.is_(False), Servers.deleted_at.is_not(None))


def _owned(user_id: int) -> list[Record] :
	return [Record(f"You own this server, by the name {row.owner or '-'}", row.id,
	               kept=row.active and row.deleted_at is None)
	        for row in GdprTransactions().rows(select(Servers).where(Servers.owner_id == user_id).order_by(Servers.id))]


register("Servers you own", _owned, lambda user_id : GdprTransactions().apply(
	update(Servers).where(Servers.owner_id == user_id, _LEFT).values(owner_id=None, owner="")), tables=("servers",),
         on_removal="Your name and ID are removed from servers I have left. While I'm in a server, I need to know its owner.")

# A network of a home server the bot is in works because it knows the owner, like the server itself. Not by `active`,
# which is off for every server for a moment each hour (tasks/ServerTasks.py).
_HOME_LEFT = ServerNetworks.home_server_id.in_(select(Servers.id).where(Servers.deleted_at.is_not(None)))


def _networks(user_id: int) -> list[Record] :
	left = {row.id for row in GdprTransactions().rows(select(ServerNetworks).where(_HOME_LEFT))}
	return [Record(f"Your server network {row.name}, made {day(row.created_at)}", row.home_server_id, kept=row.id not in left)
	        for row in GdprTransactions().rows(select(ServerNetworks).where(ServerNetworks.owner_id == user_id)
	                                           .order_by(ServerNetworks.id))] + \
		[Record(f"You added this server to a network, {day(row.created_at)}", row.server_id)
		 for row in GdprTransactions().rows(select(ServerNetworkMembers).where(ServerNetworkMembers.added_by == user_id)
		                                    .order_by(ServerNetworkMembers.id))] + \
		[Record(f"You made role pair {row.id} of a network, {day(row.created_at)}", row.target_server_id)
		 for row in GdprTransactions().rows(select(RoleSyncPairs).where(RoleSyncPairs.created_by == user_id)
		                                    .order_by(RoleSyncPairs.id))]


register("Server networks", _networks, lambda user_id : GdprTransactions().apply(
	delete(ServerNetworks).where(ServerNetworks.owner_id == user_id, _HOME_LEFT),
	update(ServerNetworkMembers).where(ServerNetworkMembers.added_by == user_id).values(added_by=NOBODY),
	update(RoleSyncPairs).where(RoleSyncPairs.created_by == user_id).values(created_by=NOBODY)),
         tables=("server_networks", "server_network_members", "role_sync_pairs"),
         on_removal="Your ID is removed from the servers and role pairs you added. A network whose home server I have left is deleted. While "
                    "I'm in the home server, I need to know whose network it is; delete it with /network delete.")

register("The bot's own team", lambda user_id : [
	Record(f"You are on the team, as {row.role}") for row in
	GdprTransactions().rows(select(Staff).where(Staff.uid == user_id))], None, tables=("staff",),
         on_removal="This stays for as long as you are on the team.")

register("Your objection to member standing", lambda user_id : [
	Record(f"Member standing is off for you on every server, since {day(row.since)}") for row in
	GdprTransactions().rows(select(StandingObjections).where(StandingObjections.user_id == user_id))], None,
         tables=("standing_objections",),
         on_removal="This stays, because without it member standing would come back on. Ask us if you want it back on: then it is "
                    "deleted.")

register("Your removal requests", lambda user_id : [
	Record(f"Asked {day(row.requested_at)}, planned for {day(row.purge_at)}, cancelled {day(row.cancelled_at)}, "
	       f"carried out {day(row.done_at)}")
	for row in GdprTransactions().rows(select(GdprRemovals).where(GdprRemovals.user_id == user_id).order_by(
		GdprRemovals.id))], None, tables=("gdpr_removals",),
         on_removal="This stays, to show what happened to your request. It is deleted 2 years after your request was carried "
                    "out or cancelled.")
