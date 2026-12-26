"""What a server picked for ticket transcripts, and what members are told about them (section 07, items 07-5 and 07-6).

Everything about transcripts asks available() first. While the feature waits in classes/gdpr/Pending.py, nothing is made,
stored or sent, and members are told that nothing is stored, which is then true.

- After that it's still off on every server, until someone with Manage Server picks a period and accepts the terms
  (switch_on, TranscriptTerms.py). is_on() asks for all of it, and for a key to encrypt with (TranscriptCrypto.py): new
  transcripts are only made while it's True. What is stored already can always be read, marked and deleted.
- What a member is told when their ticket opens is saved with the ticket (agree). A ticket without that never gets a
  transcript, and it's never stored for longer than they were told, whatever the server picks later. The exception is a
  mark by staff, with a reason (TranscriptMarks.py), and members are told about that too.
- A shorter period also counts for the transcripts that exist, but none of them goes within NOTICE_DAYS: until then, staff
  can pick a longer period again (or get premium back, for marks) and nothing is lost. See apply_period().

change() is what the command and the dashboard use. The caller checks the "tickets.manage" scope. switch_on() and
switch_off() check Manage Server themselves.
"""
from datetime import datetime, timedelta, timezone

import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import Refused
from classes.gdpr import Pending
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.support.PermissionNotice import humanize_permission
from classes.support.RetentionPolicy import TICKET_RETENTION_DAYS
from classes.tickets import TranscriptCrypto, TranscriptTerms
from database.database import TicketTranscriptTerms
from database.transactions.TranscriptTransactions import TranscriptTransactions
from resources.configs.ConfigMapping import ConfigMapping

FEATURE = "transcripts"
NOT_YET = "Ticket transcripts aren't available yet."

YEAR = 365
# What a server can pick, and what is suggested.
MIN_DAYS, SUGGESTED_DAYS, MAX_DAYS = 30, 2 * YEAR, 5 * YEAR
# How long a mark can keep a transcript, counted from when the ticket closed. Needs premium.
MARK_DAYS = 10 * YEAR
# How long a transcript stays at least, once the server's period got shorter.
NOTICE_DAYS = 30
# What the command offers; the dashboard can send any number of days between the limits.
PERIODS = (30, 90, 180, YEAR, 2 * YEAR, 3 * YEAR, 5 * YEAR)

POST_PERMISSIONS = ["view_channel", "send_messages", "attach_files"]
# In the footer of a modmail reply in the thread: who the member saw as its writer.
SEEN_AS = "The member sees: "


def available() -> bool :
	return not Pending.is_pending(FEATURE)


def need_available() -> None :
	if not available() :
		raise Refused(NOT_YET)


# == Reading ==

def _picked(guild_id: int) -> int | None :
	"""The period that the server picked, or None."""
	picked = ConfigData().get_key(guild_id, ConfigMapping.TRANSCRIPT_DAYS)
	return min(max(picked, MIN_DAYS), MAX_DAYS) if type(picked) is int else None


def days(guild_id: int) -> int :
	"""How long the server's new transcripts are stored."""
	return _picked(guild_id) or SUGGESTED_DAYS


def switched_on(guild_id: int) -> bool :
	"""Whether the server wants transcripts. It can still wait for something: see why_waiting()."""
	return available() and ConfigData().get_toggle(guild_id, ConfigMapping.TRANSCRIPTS_ENABLED) and _picked(guild_id) is not None


def why_waiting(guild_id: int) -> str | None :
	"""Why no transcripts are made while they're switched on, or None."""
	if TranscriptCrypto.problem() :
		return TranscriptCrypto.NO_KEY
	if not TranscriptTerms.accepted(guild_id) :
		return "The terms for storing transcripts changed. Read and accept them with `/ticket transcripts on`."
	return None


def is_on(guild_id: int) -> bool :
	"""Whether tickets that close now get a transcript."""
	return switched_on(guild_id) and why_waiting(guild_id) is None


def sends_copy(guild_id: int) -> bool :
	return ConfigData().get_toggle(guild_id, ConfigMapping.TRANSCRIPT_DM, default="ENABLED")


def channel_of(guild: discord.Guild) -> discord.TextChannel | None :
	"""The transcript channel, if the server has one that still exists."""
	found = guild.get_channel(LogRouter.channel_id(guild.id, ConfigMapping.TRANSCRIPT_CHANNEL) or 0)
	return found if isinstance(found, discord.TextChannel) else None


def channel_problem(channel: discord.TextChannel) -> str | None :
	"""Why transcripts can't go to this channel, or None. Asked when it's picked and again for each transcript."""
	if channel.permissions_for(channel.guild.default_role).view_channel :
		return f"Everyone on the server can see {channel.mention}. Pick a channel that only staff can see."
	missing = check_missing_channel_permissions(channel, POST_PERMISSIONS)
	if missing :
		return f"I need these permissions in {channel.mention}: {', '.join(map(humanize_permission, missing))}."
	return None


def describe(period: int) -> str :
	if period % YEAR :
		return f"{period} days"
	return "1 year" if period == YEAR else f"{period // YEAR} years"


# == How long ==

def apply_period(guild_id: int) -> str | None :
	"""Gives the transcripts that exist the period of now: after a change, and every hour because premium can end.
	Returns what staff should know, or None if nothing goes sooner than it would have."""
	premium = AccessControl().is_premium(guild_id)
	sooner = TranscriptTransactions().settle(
		guild_id, days(guild_id), datetime.now(timezone.utc) + timedelta(days=NOTICE_DAYS), marks=premium)
	if not sooner :
		return None
	number = f"{len(sooner)} transcripts that you already have go" if len(sooner) > 1 else "1 transcript that you already have goes"
	lost, others = not premium and any(marked for _, marked in sooner), not premium and all(marked for _, marked in sooner)
	why = "Marks that keep a transcript for longer only count with premium" if lost else ""
	if not others :
		why += f"{', and transcripts' if why else 'Transcripts'} are now stored for {describe(days(guild_id))}"
	prevent = "get premium back" if others else "pick a longer period with `/ticket transcripts settings`"
	return (f"{why}, so {number} sooner than planned, the first on "
	        f"{discord.utils.format_dt(min(date for date, _ in sooner), 'D')}. To prevent that, {prevent} before that day.")


# == What members are told ==

def promised(guild_id: int, ticket_id: int | None = None) -> TicketTranscriptTerms | None :
	"""What was saved for this ticket when it opened, or without a ticket what a new one gets. None: no transcript."""
	if not available() :
		return None
	if ticket_id is not None :
		return TranscriptTransactions().terms(ticket_id)
	return TicketTranscriptTerms(days=days(guild_id), dm_copy=sends_copy(guild_id)) if is_on(guild_id) else None


def what_is_kept(terms: TicketTranscriptTerms, contact: bool) -> str :
	"""What is stored of a ticket, for its opening message. Only true for what agree() saved."""
	thing, period = "conversation" if contact else "ticket", describe(terms.days)
	copy = (" You get a copy by DM." if contact else " You get a copy by DM, if you're still in the ticket.") \
		if terms.dm_copy else ""
	where = "Your messages are passed on to a private thread on the server. " if contact else ""
	return (f"{where}When this {thing} closes, I store a copy of it, images included, for at most {period}.{copy} The server keeps "
	        f"it to handle your question, to show what was agreed, and for disputes and safety. The staff for these {thing}s and "
	        f"members with Manage Server can read it (after {describe(MAX_DAYS)} only Manage Server). Staff can keep a single "
	        f"{thing} for up to {describe(MARK_DAYS)}, if they write down why. Please leave out sensitive details that aren't "
	        f"needed. The thread stays on Discord until the server's staff delete it, and they can keep a copy there too. To ask "
	        f"for deletion, use `/gdpr removal`. I keep a record of the {thing} (who opened it, when, who handled it and why it was "
	        f"closed) until {TICKET_RETENTION_DAYS} days after it closes.")


def agree(guild_id: int, ticket_id: int) -> None :
	"""Saves what the member is told now. Called when a ticket opens."""
	if is_on(guild_id) :
		TranscriptTransactions().agree(ticket_id, days(guild_id), sends_copy(guild_id))


# == Switching on and off ==

def _need_manager(by: discord.Member) -> None :
	if not by.guild_permissions.manage_guild :
		raise Refused("You need Manage Server to switch transcripts on or off.")


def check_switch_on(by: discord.Member, period: int) -> None :
	"""Raises Refused if this member can't switch transcripts on with this period. Asked before they read the terms too."""
	need_available()
	_need_manager(by)
	if TranscriptCrypto.problem() :
		raise Refused(f"Transcripts can't be switched on. {TranscriptCrypto.NO_KEY}")
	_check_period(period)


def switch_on(by: discord.Member, period: int, version: int) -> str :
	"""Switches transcripts on for new tickets. `version`: the terms that this member read and accepts. Returns what a
	shorter period does to the transcripts that exist, or an empty text."""
	check_switch_on(by, period)
	if version != TranscriptTerms.VERSION :
		raise Refused("The terms changed in the meantime. Read them again first.")
	guild = by.guild
	TranscriptTerms.accept(by)
	ConfigData().add_key(guild.id, ConfigMapping.TRANSCRIPT_DAYS, str(period), overwrite=True)
	ConfigData().add_key(guild.id, ConfigMapping.TRANSCRIPTS_ENABLED, "ENABLED", overwrite=True)
	if not is_on(guild.id) :  # a failed write of a setting is only logged
		raise Refused("This could not be saved. Try again in a minute.")
	LogRouter.post(guild, LogCategory.BOT_SETTINGS, entries.ticket_setting(
		f"📄 {by.mention} switched ticket transcripts on and accepted the terms (version {version}). They are stored for "
		f"{describe(period)}."))
	return _tell_what_goes(guild)


def switch_off(by: discord.Member) -> None :
	"""No new transcripts, also not of tickets that are open now. What is stored stays until its time is over."""
	need_available()
	_need_manager(by)
	if not ConfigData().get_toggle(by.guild.id, ConfigMapping.TRANSCRIPTS_ENABLED) :
		raise Refused("Transcripts are off already.")
	ConfigData().add_key(by.guild.id, ConfigMapping.TRANSCRIPTS_ENABLED, "DISABLED", overwrite=True)
	LogRouter.post(by.guild, LogCategory.BOT_SETTINGS, entries.ticket_setting(f"📄 {by.mention} switched ticket transcripts off."))


# == Changing ==

def show(guild: discord.Guild) -> str :
	"""The settings, for staff."""
	channel, period = channel_of(guild), describe(days(guild.id))
	where = channel.mention if channel else "not posted in a channel"
	problem = f"\n⚠️ {why}" if channel and (why := channel_problem(channel)) else ""
	on = "off. Switch them on with `/ticket transcripts on`" if not switched_on(guild.id) else "on" \
		if (waits := why_waiting(guild.id)) is None else f"⚠️ on, but none are made. {waits}"
	return (f"**Transcripts of closed tickets**\n- **Transcripts:** {on}\n- **Channel:** {where}\n- **Stored for:** {period}\n- **Copy for the member by "
	        f"DM:** {'yes' if sends_copy(guild.id) else 'no'}{problem}")


def _check_period(period: int) -> None :
	if period > MAX_DAYS :
		raise Refused(f"Transcripts can be stored for {describe(MAX_DAYS)} at most. With premium, staff can keep single tickets "
		              f"longer with `/ticket transcripts mark`.")
	if period < MIN_DAYS :
		raise Refused(f"Transcripts are stored for at least {MIN_DAYS} days.")


def _tell_what_goes(guild: discord.Guild) -> str :
	"""Applies the period after a change, and tells the staff if that costs transcripts."""
	warning = apply_period(guild.id) or ""
	if warning :
		LogRouter.post(guild, LogCategory.MODERATION, entries.ticket_setting(f"📄 {warning}"))
	return warning


def change(by: discord.Member, channel: discord.TextChannel | None = None, period: int | None = None,
           dm_copy: bool | None = None, no_channel: bool = False) -> str :
	"""Changes what is given and logs it. Raises Refused, and then nothing has changed. Returns what this does to the
	transcripts that exist, or an empty text."""
	need_available()
	guild, changes, lines = by.guild, {}, []
	if channel is not None :
		if not channel.permissions_for(by).view_channel :
			raise Refused(f"You can't see {channel.mention} yourself.")
		if problem := channel_problem(channel) :
			raise Refused(problem)
		changes[ConfigMapping.TRANSCRIPT_CHANNEL] = str(channel.id)
		lines.append(f"are posted in {channel.mention}")
	elif no_channel :
		lines.append("aren't posted in a channel")
	if period is not None :
		_check_period(period)
		changes[ConfigMapping.TRANSCRIPT_DAYS] = str(period)
		lines.append(f"are stored for {describe(period)}")
	if dm_copy is not None :
		changes[ConfigMapping.TRANSCRIPT_DM] = "ENABLED" if dm_copy else "DISABLED"
		lines.append(("are" if dm_copy else "aren't") + " sent to the member by DM")
	if not lines :
		raise Refused("Nothing to change.")
	for key, value in changes.items() :
		ConfigData().add_key(guild.id, key, value, overwrite=True)
	if no_channel :
		ConfigData().remove_key(guild.id, ConfigMapping.TRANSCRIPT_CHANNEL)
	LogRouter.post(guild, LogCategory.BOT_SETTINGS, entries.ticket_setting(
		f"📄 {by.mention} changed the ticket transcripts: they {', and '.join(lines)}."))
	return _tell_what_goes(guild) if period is not None else ""
