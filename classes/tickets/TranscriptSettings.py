"""What a server picked for ticket transcripts, and what members are told about them (section 07, items 07-5 and 07-6).

Everything about transcripts asks available() first. While the feature waits in classes/gdpr/Pending.py, nothing is made,
stored or sent, and members are told that nothing is stored, which is then true.

- What a member is told when their ticket opens is saved with the ticket (agree). A ticket without that never gets a
  transcript, and it's never stored for longer than they were told, whatever the server picks later.
- A server without premium has a lower limit. After premium ends that limit counts again, also for a longer period that
  was picked before.
- A shorter period also counts for the transcripts that exist, but none of them goes within NOTICE_DAYS: until then, staff
  can pick a longer period again (or get premium back) and nothing is lost. See apply_period().

change() is what the command and the dashboard use. The caller checks the "tickets.manage" scope.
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
from database.transactions.TranscriptTransactions import TranscriptTransactions
from resources.configs.ConfigMapping import ConfigMapping

FEATURE = "transcripts"
NOT_YET = "Ticket transcripts aren't available yet."

YEAR = 365
MIN_DAYS, DEFAULT_DAYS = 30, 2 * YEAR
FREE_DAYS, PREMIUM_DAYS = 5 * YEAR, 10 * YEAR
# How long a transcript stays at least, once the server's period got shorter.
NOTICE_DAYS = 30
# What the command offers; the dashboard can send any number of days between the limits.
PERIODS = (30, 90, 180, YEAR, 2 * YEAR, 3 * YEAR, 5 * YEAR, 7 * YEAR, 10 * YEAR)

POST_PERMISSIONS = ["view_channel", "send_messages", "attach_files"]
# In the footer of a modmail reply in the thread: who the member saw as its writer.
SEEN_AS = "The member sees: "


def available() -> bool :
	return not Pending.is_pending(FEATURE)


def need_available() -> None :
	if not available() :
		raise Refused(NOT_YET)


# == Reading ==

def most_days(guild_id: int) -> int :
	"""The longest period this server can pick."""
	return PREMIUM_DAYS if AccessControl().is_premium(guild_id) else FREE_DAYS


def days(guild_id: int) -> int :
	"""How long the server's new transcripts are stored."""
	picked = ConfigData().get_key(guild_id, ConfigMapping.TRANSCRIPT_DAYS, DEFAULT_DAYS)
	return min(max(picked, MIN_DAYS), most_days(guild_id)) if type(picked) is int else DEFAULT_DAYS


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
	sooner = TranscriptTransactions().settle(guild_id, days(guild_id), datetime.now(timezone.utc) + timedelta(days=NOTICE_DAYS))
	if not sooner :
		return None
	number = f"{len(sooner)} transcripts that you already have go" if len(sooner) > 1 else "1 transcript that you already have goes"
	return (f"Transcripts are now stored for {describe(days(guild_id))}, so {number} sooner than planned, the first on "
	        f"{discord.utils.format_dt(min(sooner), 'D')}. To prevent that, pick a longer period before that day with `/ticket "
	        f"transcripts settings`. More than {describe(FREE_DAYS)} needs premium.")


# == What members are told ==

def what_is_kept(guild: discord.Guild, contact: bool) -> str :
	"""What is stored of a ticket, for its opening message. Only true together with agree()."""
	thing, period = "conversation" if contact else "ticket", describe(days(guild.id))
	copy = (" You get a copy by DM." if contact else " You get a copy by DM, if you're still in the ticket.") \
		if sends_copy(guild.id) else ""
	where = "Your messages are passed on to a private thread on the server. " if contact else ""
	return (f"{where}When this {thing} closes, I store a transcript of it, images included, for at most {period}.{copy} The staff "
	        f"who handle these {thing}s and members with Manage Server can read it. The thread stays on Discord until the "
	        f"server's staff delete it, and they can keep a copy of the transcript there too. To ask for deletion, use "
	        f"`/gdpr removal`. I keep a record of the {thing} (who opened it, when, who handled it and why it was closed) until "
	        f"{TICKET_RETENTION_DAYS} days after it closes.")


def agree(guild_id: int, ticket_id: int) -> None :
	"""Saves what the member is told now. Called when a ticket opens."""
	if available() :
		TranscriptTransactions().agree(ticket_id, days(guild_id), sends_copy(guild_id))


# == Changing ==

def show(guild: discord.Guild) -> str :
	"""The settings, for staff."""
	channel, period = channel_of(guild), describe(days(guild.id))
	where = channel.mention if channel else "not posted in a channel"
	problem = f"\n⚠️ {why}" if channel and (why := channel_problem(channel)) else ""
	return (f"**Transcripts of closed tickets**\n- **Channel:** {where}\n- **Stored for:** {period}\n- **Copy for the member by "
	        f"DM:** {'yes' if sends_copy(guild.id) else 'no'}{problem}")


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
		if period > most_days(guild.id) :
			raise Refused(f"Transcripts can be stored for {describe(most_days(guild.id))} at most"
			              + ("." if most_days(guild.id) == PREMIUM_DAYS else f", or {describe(PREMIUM_DAYS)} with premium."))
		if period < MIN_DAYS :
			raise Refused(f"Transcripts are stored for at least {MIN_DAYS} days.")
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
	warning = (apply_period(guild.id) if period is not None else None) or ""
	if warning :
		LogRouter.post(guild, LogCategory.MODERATION, entries.ticket_setting(f"📄 {warning}"))
	return warning
