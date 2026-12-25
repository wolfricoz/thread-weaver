"""How long transcripts are stored, and who may read them (section 07, item 07-6).

- A transcript goes on its `expires_at`, with the daily purge that is registered here. The server picks the period
  (TranscriptSettings.py): 2 years by default, 5 at most, or 10 with premium. The member never gets a longer one than they
  were told.
- Every hour, apply_periods() compares what is stored with what the server may store now. If premium ended, the server is
  told in its moderation log and its owner by DM, and nothing goes in the first 30 days.
- Everything goes with the server's row, 30 days after the bot left.
- may_read() decides who may read one: Manage Server, and the staff role of the ticket's type.
"""
import logging

import discord
from sqlalchemy import or_

from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Roles import safe_name
from classes.safety.Alerts import owner_of
from classes.support import RetentionPolicy
from classes.tickets import Tickets, TranscriptSettings
from database.database import TicketTranscripts
from database.transactions.TicketTransactions import TicketTransactions
from database.transactions.TranscriptTransactions import TranscriptTransactions

RetentionPolicy.register("ticket transcripts", TranscriptSettings.PREMIUM_DAYS, lambda days : TranscriptTransactions().purge(days))


# == How long ==

async def apply_periods(bot: discord.Client) -> None :
	"""Applies every server's period to the transcripts it has, and warns the ones that lose some."""
	if not TranscriptSettings.available() :
		return
	for server_id in TranscriptTransactions().servers() :
		guild = bot.get_guild(server_id)
		if guild is not None and (warning := TranscriptSettings.apply_period(server_id)) :
			LogRouter.post(guild, LogCategory.MODERATION, entries.ticket_setting(f"📄 {warning}"))
			Queue().add(tell_owner(guild, f"📄 {warning}"), priority=0)


async def tell_owner(guild: discord.Guild, text: str, view: discord.ui.View | None = None) -> bool :
	"""A DM to the server's owner. False if they can't be reached."""
	owner, options = await owner_of(guild), {"view" : view} if view else {}
	if owner is None :
		return False
	try :
		await owner.send(f"**{safe_name(guild.name)}**\n{text}"[:2000], allowed_mentions=discord.AllowedMentions.none(), **options)
		return True
	except discord.HTTPException as e :
		logging.info(f"The owner of {guild.id} can't be reached by DM: {type(e).__name__}")
		return False


# == Who may read them ==

def _handles(member: discord.Member) -> list[int] :
	"""The ticket types whose staff role this member has."""
	roles = {role.id for role in member.roles}
	return [kind.id for kind in TicketTransactions().types(member.guild.id) if kind.staff_role_id in roles]


def may_read_some(member: discord.Member) -> bool :
	return member.guild_permissions.manage_guild or bool(_handles(member))


def may_read(member: discord.Member, transcript: TicketTranscripts) -> bool :
	"""Manage Server, or the staff role of the ticket's type. Once that type was removed, only Manage Server. A conversation
	through modmail has the staff's notes about the member, so not that member, unless they own the server."""
	if transcript.server_id != member.guild.id :
		return False
	if member.id == member.guild.owner_id :
		return True
	if transcript.source == Tickets.MODMAIL and transcript.opener_id == member.id :
		return False
	return member.guild_permissions.manage_guild or transcript.type_id in _handles(member)


def readable_by(member: discord.Member, offset: int, limit: int) -> tuple[list[TicketTranscripts], int] :
	"""A page of the transcripts that this member may read, newest first, and how many there are. The same rule as may_read."""
	which = []
	if member.id != member.guild.owner_id :
		which.append(or_(TicketTranscripts.source != Tickets.MODMAIL, TicketTranscripts.opener_id != member.id))
		if not member.guild_permissions.manage_guild :
			which.append(TicketTranscripts.type_id.in_(_handles(member)))
	return TranscriptTransactions().for_server(member.guild.id, *which, offset=offset, limit=limit)
