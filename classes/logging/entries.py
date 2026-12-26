"""What one log entry looks like. LogRouter combines, routes and sends them (classes/logging/LogRouter.py).

LogEntry is the shape; below it is one function per event that builds its text, so every place that logs the
same event looks the same. Add yours here instead of writing the text where the event happens.

An entry is one to a few lines of text, which LogRouter posts as an embed. Nobody is ever pinged by it, so mentions (<@id>, <#id>) are fine.
Text written by members goes through discord.utils.escape_markdown() first.
"""
from dataclasses import dataclass

import discord

from classes.permissions.Overrides import names_of
from classes.support import Durations
from classes.support.PermissionNotice import humanize_permission
from classes.templating import fit
from data.enums.AutoMod import Action, DONE_LABELS
from data.enums.Cases import CASE_LABELS, SOURCE_LABELS
from resources.configs.ConfigMapping import channels, log_channels, roles

MAX_VALUE = 300


@dataclass(frozen=True)
class LogEntry :
	"""One line or block in a log channel, plus what the ignore lists look at."""
	text: str
	# Where it happened (channel, thread or category) and whose event it is. The ignore lists check these; leave
	# them out for an entry that must be logged whoever did it, such as a setting change.
	channel: discord.abc.GuildChannel | discord.Thread | None = None
	member: discord.Member | discord.User | None = None
	# Name and content of a file to post with it.
	file: tuple[str, bytes] | None = None
	# Buttons, or a whole layout (then without text). Such an entry gets a message of its own.
	view: discord.ui.View | discord.ui.LayoutView | None = None


def one_line(text) -> str :
	"""Text on one line and cut to a sensible length, so a value can't pose as another log entry."""
	text = " ".join(str(text).split())
	return text if len(text) <= MAX_VALUE else f"{text[:MAX_VALUE]}…"


def setting_change(changes: dict, user_name: str | None) -> LogEntry :
	"""Bot settings that changed: the new value per key, None for a key that was removed. No member is given, so
	the ignore lists never hide a setting change."""
	lines = [f"[CONFIG CHANGE] {one_line(user_name or 'Someone')} changed the configuration:"]
	for key, value in changes.items() :
		shown = "removed" if value is None or value == "" else one_line(value)
		if shown.isdecimal() :
			name = str(key).upper()
			shown = f"<#{shown}>" if name in channels + log_channels else f"<@&{shown}>" if name in roles else shown
		lines.append(f"- `{key}`: {shown}")
	return LogEntry("\n".join([*lines, "-# Turn this log off with `/config toggles`, key `LOG_CONFIG_CHANGES`."]))


def role_not_given(member: discord.Member, reason: str) -> LogEntry :
	"""An automatic role the bot refused to give (classes/automation/Actions.py). `reason` can't ping."""
	return LogEntry(f"⚠️ {member.mention} didn't get an automatic role. {reason}", member=member)


def temporary_role_stuck(user_id: int, reason: str) -> LogEntry :
	"""A temporary role the bot can't take off. No member, so the ignore lists never hide it."""
	return LogEntry(f"⚠️ I can't take a temporary role off <@{user_id}>, and will keep trying. {reason}")


def role_not_taken(member: discord.Member, role: discord.Role, reason: str) -> LogEntry :
	"""A role that should have ended but that the bot couldn't take away (classes/boosts/Perks.py)."""
	return LogEntry(f"⚠️ I couldn't take {role.mention} from {member.mention}, so please do it yourself. {reason}",
	                member=member)


def boost_channel_gone() -> LogEntry :
	"""A new booster wasn't thanked (classes/boosts/ThankYou.py)."""
	return LogEntry("⚠️ I couldn't thank a new booster: the channel for it was deleted. Pick another one with "
	                "`/boost setup`.")


def booster_role_changed(member: discord.Member, role_id: int, name: str, new_icon: bool) -> LogEntry :
	"""A booster made or changed their own role (classes/boosts/CustomRoles.py). For staff to look at: the bot can't
	judge a name or a picture."""
	return LogEntry(f"💜 {member.mention} set their booster role: <@&{role_id}>, named **{plain(name)}**"
	                f"{', with a new icon' if new_icon else ''}. You can delete it like any other role.")


def booster_role_problem(problem: str) -> LogEntry :
	"""Something about the booster roles that staff have to fix. `problem` can't ping."""
	return LogEntry(f"⚠️ Booster roles: {problem}")


def digest_channel_gone(server: str) -> LogEntry :
	"""The weekly digest stopped (classes/analytics/Digest.py). Names the server, because the owner can get it by DM."""
	return LogEntry(f"⚠️ The weekly digest of **{plain(server)}** has stopped: its channel was deleted. Pick another one "
	                f"with `/digest channel`.")


def feeds_paused(text: str) -> LogEntry :
	"""Feeds the bot stopped checking, and why (classes/feeds/Posting.py)."""
	return LogEntry(text)


def role_panel(text: str) -> LogEntry :
	"""A change to a role panel, or a problem with one. No member, so the ignore lists never hide it."""
	return LogEntry(text)


def ticket_setting(text: str) -> LogEntry :
	"""A change to a ticket panel or type (classes/tickets/Panels.py). No member, so the ignore lists never hide it."""
	return LogEntry(text)


def ticket(thread_id: int | None, number: int, kind: str, what: str, by: str | None = None, channel=None) -> LogEntry :
	"""Something happened to a ticket: "opened", "closed". Never who opened it or what was said: more staff can read the
	log than the ticket, and the ticket can be about one of them."""
	where = f" (<#{thread_id}>)" if thread_id else ""
	return LogEntry(f"🎫 Ticket #{number}{where}, {discord.utils.escape_markdown(one_line(kind))}: **{what}**"
	                f"{f' {by}' if by else ''}.", channel=channel)


def ticket_problem(kind: str, why: str) -> LogEntry :
	"""A member couldn't open this kind of ticket, and staff can fix it."""
	return LogEntry(f"⚠️ Members can't open the ticket **{discord.utils.escape_markdown(one_line(kind))}**. {why}")


def modmail_block(user, by, blocked: bool) -> LogEntry :
	"""The reason is in /modmail blocks."""
	return LogEntry(f"📨 {by.mention} {'blocked' if blocked else 'unblocked'} {who(user)} "
	                f"{'from' if blocked else 'for'} modmail.")


def permission_template(user_id: int, action: str, name: str) -> LogEntry :
	"""A permission template that was created, changed or deleted (/permissions template)."""
	shown = discord.utils.escape_markdown(one_line(name))
	return LogEntry(f"🔐 <@{user_id}> {action} the permission template **{shown}**.")


# == What entries are made of ==

# Longer message texts are cut in the entry and posted in full as a file.
MAX_QUOTE = 1000


def who(user) -> str :
	"""A member as mention and name: the mention alone shows nothing once they have left."""
	if isinstance(user, discord.Object) or user is None :
		return f"<@{user.id}>" if user is not None else "someone"
	return f"{user.mention} ({discord.utils.escape_markdown(one_line(str(user)))})"


def quote(text: str | None) -> str :
	"""A member's text as a quote. Every line is marked, so it can't pose as part of the log."""
	if not text :
		return "> *(no text)*"
	if len(text) > MAX_QUOTE :
		text = f"{text[:MAX_QUOTE]}…"
	return "\n".join(f"> {line}" for line in discord.utils.escape_markdown(text).splitlines())


def _by(by, reason: str | None = None) -> str :
	"""Who did it and why, as far as Discord's audit log says."""
	text = f" by {who(by)}" if by is not None else ""
	return f"{text}. Reason: {discord.utils.escape_markdown(one_line(reason))}" if reason else text


# == Messages ==
# Their text goes to the server's own log channel and nowhere else: not to the database, not into the bot's log or an
# exception's message (that would reach Sentry).

def _extras(message: discord.Message) -> list[str] :
	"""What a message had besides text."""
	names = [attachment.filename for attachment in message.attachments] + [sticker.name for sticker in message.stickers]
	lines = [f"-# With: {discord.utils.escape_markdown(one_line(', '.join(names)))}"] if names else []
	return lines + ["-# With an embed"] if message.embeds else lines


def message_deleted(channel, message: discord.Message | None) -> LogEntry :
	"""A deleted message; None when the bot no longer had it in memory. `channel` needs an id only."""
	if message is None :
		return LogEntry(f"🗑️ **Message deleted** in <#{channel.id}>. Its content is not available.", channel=channel)
	lines = [f"🗑️ **Message deleted** in <#{channel.id}>, written by {who(message.author)} "
	         f"{discord.utils.format_dt(message.created_at, 'R')}", quote(message.content), *_extras(message)]
	file = ("message.txt", message.content.encode()) if len(message.content) > MAX_QUOTE else None
	return LogEntry("\n".join(lines), channel=channel, member=message.author, file=file)


def messages_deleted(channel, messages: list[discord.Message], total: int) -> LogEntry :
	"""Messages deleted together, with the ones the bot still had (and may log) in a file."""
	text = f"🗑️ **{total} messages deleted at once** in <#{channel.id}>."
	if not messages :
		return LogEntry(f"{text} Their content is not available.", channel=channel)
	if len(messages) < total :
		text += f" The file has {len(messages)} of them; the rest is not available."
	blocks = []
	for message in sorted(messages, key=lambda m : m.id) :
		names = [attachment.filename for attachment in message.attachments]
		# Indented, so a member's text can't pose as another message.
		body = [f"    {line}" for line in (message.content or "(no text)").splitlines()]
		if names :
			body.append(f"    (files: {', '.join(names)})")
		head = f"[{message.created_at:%Y-%m-%d %H:%M:%S} UTC] {one_line(str(message.author))} ({message.author.id})"
		blocks.append("\n".join([head, *body]))
	return LogEntry(text, channel=channel, file=("deleted-messages.txt", "\n\n".join(blocks).encode()))


def purged(by, channel, total: int, filters: str) -> LogEntry :
	"""A finished /purge. `filters` says which messages it was limited to; it can't ping and quotes no message."""
	only = f"\n-# Only messages {filters}" if filters else ""
	return LogEntry(f"🧹 {who(by)} deleted **{total}** message{'s' if total != 1 else ''} in <#{channel.id}> with `/purge`.{only}")


def regex_cleanup(channel, total: int) -> LogEntry :
	"""What the forum clean-up deleted in one post."""
	return LogEntry(f"🧹 Automated clean-up deleted **{total}** message{'s' if total != 1 else ''} in <#{channel.id}> that matched "
	                f"the forum's regex.")


def message_edited(channel, before: discord.Message | None, after: discord.Message) -> LogEntry :
	"""An edited message; `before` is None when the bot no longer had it in memory."""
	lines = [f"✏️ **Message edited** in <#{channel.id}> by {who(after.author)}: {after.jump_url}", "**Before**",
	         quote(before.content) if before else "> *(content not available)*", "**After**", quote(after.content)]
	kept = {attachment.id for attachment in after.attachments}
	removed = [attachment.filename for attachment in before.attachments if attachment.id not in kept] if before else []
	if removed :
		lines.append(f"-# Files removed: {discord.utils.escape_markdown(one_line(', '.join(removed)))}")
	old = before.content if before else "(not available)"
	file = None
	if max(len(old), len(after.content)) > MAX_QUOTE :
		file = ("message.txt", f"== Before ==\n{old}\n\n== After ==\n{after.content}\n".encode())
	return LogEntry("\n".join(lines), channel=channel, member=after.author, file=file)


# == Members ==

def member_joined(member: discord.Member) -> LogEntry :
	return LogEntry(f"📥 {who(member)} **joined**. Account made {discord.utils.format_dt(member.created_at, 'R')}.",
	                member=member)


def member_left(user, how: str = "left", by=None, reason: str | None = None) -> LogEntry :
	"""`how` is what happened: "left", "was kicked" or "was banned"."""
	joined = getattr(user, "joined_at", None)
	since = f"\n-# Joined {discord.utils.format_dt(joined, 'R')}" if joined else ""
	return LogEntry(f"📤 {who(user)} **{how}**{_by(by, reason)}{since}", member=user)


def nickname_changed(member: discord.Member, before: str | None, by=None, reason: str | None = None) -> LogEntry :
	old, new = (f"“{discord.utils.escape_markdown(one_line(name))}”" if name else "none" for name in (before, member.nick))
	return LogEntry(f"🏷️ {who(member)}: **nickname** changed from {old} to {new}{_by(by, reason)}", member=member)


def roles_changed(member: discord.Member, added: list, removed: list, by=None, reason: str | None = None) -> LogEntry :
	changes = [f"{verb} {' '.join(f'<@&{role.id}>' for role in roles_)}"
	           for verb, roles_ in (("got", added), ("lost", removed)) if roles_]
	return LogEntry(f"🎭 {who(member)}: **roles** {' and '.join(changes)}{_by(by, reason)}", member=member)


def timeout_changed(member: discord.Member, by=None, reason: str | None = None) -> LogEntry :
	if member.is_timed_out() :
		text = f"⏳ {who(member)} **was timed out** until {discord.utils.format_dt(member.timed_out_until, 'f')}"
	else :
		text = f"⌛ {who(member)}: **timeout** removed"
	return LogEntry(f"{text}{_by(by, reason)}", member=member)


# == Moderation and the server, from the audit log (classes/logging/AuditLogs.py) ==

def member_unbanned(user, by=None, reason: str | None = None) -> LogEntry :
	return LogEntry(f"↩️ {who(user)} **was unbanned**{_by(by, reason)}", member=user)


def members_pruned(extra, by=None, reason: str | None = None) -> LogEntry :
	"""`extra` has how many members went, and after how many days without activity."""
	count, days = getattr(extra, "members_removed", "?"), getattr(extra, "delete_member_days", "?")
	return LogEntry(f"🧹 **{count} inactive member(s) removed** (not seen for {days} days){_by(by, reason)}", member=by)


# What each kind of thing in the audit log is called, and what happened to it.
SERVER_THINGS = {"channel" : ("📁", "Channel"), "overwrite" : ("🔐", "Channel permissions"), "thread" : ("🧵", "Thread"),
                 "role"    : ("🎭", "Role"), "guild" : ("🏠", "Server settings"), "emoji" : ("😀", "Emoji"),
                 "sticker" : ("🏷️", "Sticker"), "webhook" : ("🪝", "Webhook")}
SERVER_VERBS = {"create" : "made", "update" : "changed", "delete" : "deleted"}
# Settings Discord's names don't explain. Any other is shown by its own name.
SETTING_NAMES = {"nsfw"        : "age-restricted", "slowmode_delay" : "slowmode (seconds)", "hoist" : "shown separately",
                 "user_limit"  : "member limit", "colour" : "color", "afk_timeout" : "AFK timeout (seconds)",
                 "afk_channel" : "AFK channel", "mfa_level" : "2FA for moderators", "emoji" : "related emoji",
                 "unicode_emoji" : "icon emoji", "auto_archive_duration" : "hides after (minutes)"}
# These say nothing to people, or are in the entry already.
SETTINGS_LEFT_OUT = {"id", "type", "guild", "position", "flags", "application_id", "asset", "format_type", "available",
                     "permissions_new", "allow_new", "deny_new"}
MAX_SETTINGS = 15


def _named(text) -> str :
	return f"**{discord.utils.escape_markdown(one_line(text))}**"


def _setting(value) -> str | None :
	"""A setting's value in words; None for what can't be shown, such as a picture."""
	if value is None or value == "" :
		return "none"
	if isinstance(value, bool) :
		return "on" if value else "off"
	if isinstance(value, discord.Role) or getattr(value, "type", None) is discord.Role :
		return f"<@&{value.id}>"
	if isinstance(value, (discord.Member, discord.User)) :
		return who(value)
	if isinstance(value, (discord.abc.GuildChannel, discord.Object)) :
		return f"<#{value.id}>"
	if isinstance(value, str) :
		return f"“{plain(value, 150)}”"
	if isinstance(value, (int, float, discord.Colour)) :
		return str(value)
	if isinstance(value, discord.enums.Enum) :
		return str(value.name).replace("_", " ")
	return None


def _permission_lines(before, after) -> list[str] :
	"""What changed in the permissions of a role (permissions), or of someone in a channel (allow, deny)."""
	def value(diff, name) -> int :
		return getattr(getattr(diff, name, None), "value", 0)

	def line(label, bits) -> list[str] :
		return [f"-# {label}: {', '.join(humanize_permission(name) for name in names_of(bits))}"] if bits else []

	held, given = value(before, "permissions"), value(after, "permissions")
	# An override's number is only there when it changed; what isn't denied or allowed anymore is back to the role's own.
	allowed, denied = (value(after, name) & ~value(before, name) for name in ("allow", "deny"))
	reset_ = (value(before, "allow") & ~value(after, "allow") | value(before, "deny") & ~value(after, "deny")) \
	         & ~allowed & ~denied
	return [*line("Got", given & ~held), *line("Lost", held & ~given),
	        *line("Allowed", allowed), *line("Denied", denied), *line("Back to neutral", reset_)]


def _setting_lines(action: str, before, after) -> list[str] :
	"""One line per setting that changed. For something new or deleted only its name counts, and that is shown above."""
	if action != "update" :
		return []
	old, new = dict(before), dict(after)
	lines = []
	for key in dict.fromkeys([*old, *new]) :
		if key in SETTINGS_LEFT_OUT or key in ("permissions", "allow", "deny") :
			continue
		label = SETTING_NAMES.get(key, key.replace("_", " "))
		shown = _setting(old.get(key)), _setting(new.get(key))
		lines.append(f"-# {label}: changed" if None in shown or shown[0] == shown[1] else f"-# {label}: {shown[0]} → {shown[1]}")
	left = len(lines) - MAX_SETTINGS
	return [*lines[:MAX_SETTINGS], f"-# and {left} more"] if left > 0 else lines


def server_event(entry: discord.AuditLogEntry, by, place=None, is_open: bool = True) -> LogEntry | None :
	"""Something that was made, changed or deleted: a channel, thread, role, emoji, sticker or webhook, permissions in a
	channel, or a server setting. `place` is the channel it's about, or has an id only. If not everyone who reads the log
	can see that channel (`is_open` is False), nothing is said but which one it is. None if there is nothing to say."""
	kind, _, action = entry.action.name.partition("_")
	icon, thing = SERVER_THINGS[kind]
	before, after = entry.changes.before, entry.changes.after
	name = getattr(after, "name", None) or getattr(before, "name", None) or getattr(entry.target, "name", None) \
		or getattr(place, "name", None)
	lines = [*_setting_lines(action, before, after), *_permission_lines(before, after)]
	if action == "update" and not lines :
		return None  # only its place in the list
	if kind == "guild" :
		return LogEntry("\n".join([f"{icon} **{thing} changed**{_by(by, entry.reason)}", *lines]), member=by)
	where = f" in <#{place.id}>" if place is not None else ""
	if kind == "overwrite" :
		target = entry.extra
		whose = "" if target is None else f" for <@{target.id}>" \
			if isinstance(target, (discord.Member, discord.User)) else f" for <@&{target.id}>"
		head = f"{icon} **{thing} changed**{where}{whose}"
		lines = lines if action != "delete" else ["-# Back to neutral: everything"]
	else :
		shown = {"channel" : f"<#{entry.target.id}>", "thread" : f"<#{entry.target.id}>", "role" : f"<@&{entry.target.id}>"} \
			.get(kind, "") if action != "delete" else ""
		if is_open and name :
			shown = f"{shown} ({_named(name)})" if shown else _named(name)
		if not shown :
			shown = f"`{entry.target.id}`"
		head = f"{icon} **{thing} {SERVER_VERBS[action]}**: {shown}"
		if kind == "webhook" :
			head += where
		elif kind == "thread" and getattr(place, "parent_id", None) :
			head += f" in <#{place.parent_id}>"
	if not is_open and kind != "overwrite" :
		lines = ["-# Not everyone who reads this log can see that channel, so the details are left out."]
	return LogEntry("\n".join([f"{head}{_by(by, entry.reason if is_open else None)}", *lines]), channel=place, member=by)


# == Voice ==

def voice_joined(member: discord.Member, channel) -> LogEntry :
	return LogEntry(f"🔊 {who(member)} **joined** <#{channel.id}>", channel=channel, member=member)


def voice_left(member: discord.Member, channel) -> LogEntry :
	return LogEntry(f"🔈 {who(member)} **left** <#{channel.id}>", channel=channel, member=member)


def voice_moved(member: discord.Member, before, after) -> LogEntry :
	return LogEntry(f"🔀 {who(member)} **moved** from <#{before.id}> to <#{after.id}>", channel=after, member=member)


# == Data requests (/gdpr removal) ==

def data_removal(user, what: list[str], when: str) -> LogEntry :
	"""A member asked for erasure, and this server has data about them. No member is given: an ignore list must
	not keep this from the server."""
	return LogEntry(f"🧹 {who(user)} asked for their data to be deleted. On or shortly after {when}, this server's "
	                f"records of them go: {', '.join(what)}. They can still cancel.")


def data_removal_cancelled(user) -> LogEntry :
	return LogEntry(f"🧹 {who(user)} cancelled their request to have their data deleted.")


# == Cases (classes/moderation/Cases.py). No member is given, so the ignore lists never hide a case. ==

def plain(text, room: int | None = None) -> str :
	"""Text someone typed, on one line and without formatting, so it can't pose as another line of the entry."""
	text = " ".join(str(text).split())
	if room is not None and len(text) > room :
		text = f"{text[:room]}…"
	return discord.utils.escape_markdown(text)


def case_facts(case) -> list[str] :
	"""A case's facts, one per line, for the log and /case view."""
	by = f"<@{case.moderator_id}>" if case.moderator_id else f"{SOURCE_LABELS[case.source]} (automatic)"
	lines = [f"**Member:** <@{case.member_id}> (`{case.member_id}`)", f"**By:** {by}"]
	if case.duration :
		lines.append(f"**Duration:** {Durations.describe(case.duration)}")
	lines.append(f"**Reason:** {plain(case.reason or 'no reason given')}")
	if case.evidence :
		lines.append(f"**Evidence:** {', '.join(plain(line) for line in case.evidence.splitlines() if line.strip())}")
	return lines


def case_opened(case, file: tuple[str, bytes] | None = None) -> LogEntry :
	return LogEntry("\n".join([f"**{CASE_LABELS[case.type]} · case #{case.number}**", *case_facts(case)]), file=file)


def case_edited(case, by: discord.Member, old_reason: str | None, reason: str, evidence: str,
                file: tuple[str, bytes] | None = None) -> LogEntry :
	"""The old and new reason, and what evidence was added; empty for what stayed the same."""
	lines = [f"✏️ {by.mention} changed case #{case.number} (<@{case.member_id}>)."]
	if reason :
		lines += [f"**Old reason:** {plain(old_reason or 'no reason given')}", f"**New reason:** {plain(reason)}"]
	if evidence :
		lines.append(f"**Evidence added:** {plain(evidence)}")
	if file :
		lines.append(f"**File added:** {plain(file[0])}")
	return LogEntry("\n".join(lines), file=file)


def escalation_failed(member_id: int, points: int, action: str, problem: str) -> LogEntry :
	return LogEntry(f"⚠️ <@{member_id}> reached {points} points, but the {action} for that didn't happen: {problem}")


def _run_by(user_id: int | None, otherwise: str) -> str :
	return f"by <@{user_id}>" if user_id else otherwise


def lock_stuck(failed: list) -> LogEntry :
	"""Channels that should have opened by themselves: (channel, reason) pairs."""
	names = ", ".join(f"<#{channel.id}> ({reason})" for channel, reason in failed[:10])
	return LogEntry(f"⚠️ I can't open these locked channels, and stopped trying: {names}. Fix that, then use `/unlock`.")


def schedule_stuck(locking: list, opening: list) -> LogEntry :
	"""Channels that a schedule couldn't lock or open: (channel, reason) pairs."""
	parts = [f"{verb} {', '.join(f'<#{channel.id}> ({reason})' for channel, reason in failed[:10])}"
	         for verb, failed in (("lock", locking), ("open", opening)) if failed]
	return LogEntry(f"⚠️ Scheduled locks: I can't {' or '.join(parts)}. I'll try again when the next scheduled hours begin or "
	                f"end.")


def panic_on(run_by: int | None, cause: str, fresh: bool, report: str) -> LogEntry :
	"""`cause` is "by anti-nuke" and the like, for when nobody ran it. The report's names are escaped already."""
	return LogEntry(f"🚨 **Panic mode {'switched on' if fresh else 'run again'}** {_run_by(run_by, cause)}. {report}")


def panic_off(run_by: int | None, report: str) -> LogEntry :
	return LogEntry(f"🔓 **Panic mode ended** {_run_by(run_by, 'by itself')}. {report}")


def antinuke(report: str) -> LogEntry :
	"""The names in the report are escaped already."""
	return LogEntry(report)


def raid(report: str) -> LogEntry :
	return LogEntry(report)


def staff_mode(report: str) -> LogEntry :
	"""Everything about staff mode (classes/staffmode/). No member, so the ignore lists never hide it: who had power, and
	who gave it, has to be findable. Names and reasons in the report are escaped already."""
	return LogEntry(f"🔑 {report}")


def temporary(report: str) -> LogEntry :
	"""A temporary role or permission (classes/permissions/Temporary.py). No member, so the ignore lists never hide it."""
	return LogEntry(f"⏳ {report}")


# Kinds in Discord's audit log whose name doesn't read well, for the summary of a staff mode session.
DONE = {"kick" : "members kicked", "ban" : "members banned", "unban" : "members unbanned", "bot_add" : "bots added",
        "member_prune" : "times inactive members were removed", "member_update" : "members changed",
        "member_role_update" : "members' roles changed", "member_move" : "members moved in voice",
        "member_disconnect" : "members disconnected from voice", "message_pin" : "messages pinned",
        "message_unpin" : "messages unpinned", "message_bulk_delete" : "times many messages were deleted",
        "channel_hide" : "channels hidden, to be deleted a day later", "guild_update" : "server settings changed", "overwrite_create" : "channel permissions added",
        "overwrite_update" : "channel permissions changed", "overwrite_delete" : "channel permissions removed"}
MAX_DONE = 15


def _done(action: str) -> str :
	"""What was done, in the plural: "channel_delete" is "channels deleted"."""
	if action in DONE :
		return DONE[action]
	thing, _, verb = action.rpartition("_")
	return f"{thing.replace('_', ' ')}s {SERVER_VERBS[verb]}" if thing and verb in SERVER_VERBS else action.replace("_", " ")


def staff_mode_summary(row, actions: dict) -> LogEntry :
	"""What someone did in a staff mode session that ended (classes/staffmode/Summary.py). Channels and roles are mentions:
	Discord only shows a channel's name to who can see it."""
	counts = sorted(actions.get("counts", {}).items(), key=lambda item : -item[1])
	lines = [f"📋 **Staff mode summary** of <@{row.member_id}>",
	         f"-# {discord.utils.format_dt(row.started_at, 'f')} to {discord.utils.format_dt(row.ended_at, 't')}. "
	         + (f"Approved by <@{row.approved_by}>. " if row.approved_by else "No approval was needed. ")
	         + f"It ended because: {row.end_reason}.",
	         f"**Reason:** {plain(row.reason)}"]
	lines += [f"- {_done(action).capitalize()}: **{count}**" for action, count in counts[:MAX_DONE]]
	if len(counts) > MAX_DONE :
		lines.append(f"- and {len(counts) - MAX_DONE} other kinds of changes")
	if not counts :
		lines.append("They changed nothing that Discord's audit log shows.")
	touched = {(kind, target) : None for action, kind, target in actions.get("touched", []) if not action.endswith("_delete")
	           or action.startswith("overwrite_")}
	if touched :
		lines.append("**Where:** " + ", ".join(f"<#{target}>" if kind == "channel" else f"<@&{target}>" for kind, target in touched))
	return LogEntry("\n".join(lines))


def antinuke_trust(owner: discord.Member, user: discord.abc.Snowflake, trusted: bool) -> LogEntry :
	return LogEntry(f"🛡️ {owner.mention} {'put' if trusted else 'took'} <@{user.id}> {'on' if trusted else 'off'} anti-nuke's "
	                f"trusted list.")


def antinuke_restored(by: discord.Member, report: str) -> LogEntry :
	return LogEntry(f"🛡️ {by.mention} undid anti-nuke's quarantine. {report}")


def channels_restored(run_by: int | None, channel_ids: list[int], failed: int) -> LogEntry :
	"""No names of channels that didn't come back: not everyone who reads the log may know them."""
	shown = ", ".join(f"<#{channel_id}>" for channel_id in channel_ids[:20])
	more = f" and {len(channel_ids) - 20} more" if len(channel_ids) > 20 else ""
	text = f"♻️ **Deleted channels restored** {_run_by(run_by, 'automatically')}: {shown + more if channel_ids else 'none'}."
	return LogEntry(text + (f" {failed} couldn't be restored." if failed else ""))


def case_deleted(case, by: discord.Member) -> LogEntry :
	return LogEntry(f"🗑️ {by.mention} deleted case #{case.number} ({CASE_LABELS[case.type]}, <@{case.member_id}>).")


def left_network(server: str | None) -> LogEntry :
	"""A server was taken out of its network, because it has another owner (classes/networks/Networks.py). `server` is its
	name, for the log of the home server; None in the log of the server itself."""
	which = f"**{plain(server)}**" if server else "This server"
	return LogEntry(f"🔗 {which} was taken out of the server network, because it has another owner now. Roles that members "
	                f"already have stay.")


def announced(by: discord.Member, posted: int, total: int, details: list[str] = ()) -> LogEntry :
	"""A network announcement was posted (classes/networks/Announcements.py). Never what it said. `details` is where it was
	posted, if the sender couldn't be told."""
	lines = [f"📣 {by.mention} posted a network announcement in {posted} of {total} servers.", *details]
	return LogEntry(fit("\n".join(lines), 1800))


def role_sync(text: str) -> LogEntry :
	"""Something about role sync in a server network (classes/networks/RoleSync.py). `text` can't ping."""
	return LogEntry(f"🔗 {text}")


# == Automod hits (classes/automod/Engine.py). A hit that became a case is logged by the case. ==

def automod_hit(member_id: int, channel_id: int, broken: list[tuple[str, str]], done) -> LogEntry :
	"""The rules a message broke (label, detail) and what was done; never the message itself. No member is given, so
	the ignore lists never hide a hit."""
	lines = [f"🛡️ **Automod** · <@{member_id}> in <#{channel_id}>: {automod_done(done)}"]
	lines += [f"-# {label}{f': {plain(detail, 200)}' if detail else ''}" for label, detail in broken]
	return LogEntry("\n".join(lines))


def automod_done(done) -> str :
	"""What happened, in words: a classes/automod/rules Done."""
	parts = []
	if done.case :
		length = f" for {Durations.describe(done.case.case.duration)}" if done.case.case.duration else ""
		parts.append(f"{DONE_LABELS[done.action]}{length} (case #{done.case.case.number})")
	if done.deleted :
		parts.append(DONE_LABELS[Action.DELETE])
	if done.repeat :
		parts.append("already punished for this")
	if done.problem :
		parts.append(f"⚠️ {done.problem}")
	return ", ".join(parts) or "only logged"


def spam_bot(member_id: int, evidence, text: str, done, view) -> LogEntry :
	"""The alert of the spam-bot check: who, where, the text and image, what was done, and buttons for staff. The only
	automod entry that quotes a message, so staff can tell a spam bot from a mistake."""
	where = ", ".join(f"<#{channel_id}>" for channel_id in evidence.channel_ids[:15])
	lines = [f"🚨 **Possible spam bot or hacked account** · <@{member_id}> (`{member_id}`)",
	         f"The same image {evidence.copies} times in {where}", f"What I did: {automod_done(done)}"]
	if text.strip() :
		lines.append(f"Text: {plain(text, 500)}")
	return LogEntry("\n".join(lines), file=evidence.image, view=view)
