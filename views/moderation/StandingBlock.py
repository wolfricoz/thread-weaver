"""Where staff see member standing (section 15, runbook item 15-4): /userinfo, /history, /case view and tickets.

	lines = await standing_lines(interaction.user, guild, user_id, channel)     # [] if this person may not see it

Everything here is for one member of staff, in an answer only they see. Never post it in a channel or thread: the member
is in their ticket, a modmail thread is also read by staff without access to cases, and what is posted there stays, while
standing is never stored. That is why tickets and modmail threads have a button instead of the standing itself.

Who may see it: staff with the permission `cases.view`, but never their own. Members get theirs with /gdpr data.
"""
import logging

import discord

from classes import banwatch
from classes.automation.common import Refused
from classes.kernel.StaffScopes import has_scope
from classes.standing import Levels
from classes.standing.Setup import check_available
from database.database import Tickets
from views.moderation.CaseLayout import CaseLayout
from views.tickets import TicketControls

SCOPE = "cases.view"
OBJECTED = "It's off for this member, on every server: they objected to it."
FOOTER = "-# Only for staff. It's worked out now, isn't stored, and never does anything by itself."


def may_see(viewer: discord.Member, guild: discord.Guild, user_id: int, channel) -> bool :
	"""Whether this person gets to see that member's standing here."""
	return Levels.available(guild.id) and viewer.id != user_id and has_scope(viewer, SCOPE, channel)


async def standing_lines(viewer: discord.Member, guild: discord.Guild, user_id: int, channel) -> list[str] :
	"""The member's standing, for an answer that only `viewer` sees; empty if they may not see it. Never raises for a
	standing that can't be read, so the rest of the answer still arrives."""
	if not may_see(viewer, guild, user_id, channel) :
		return []
	try :
		standing = await Levels.standing_of(guild, user_id)
	except Levels.Objected :
		return ["### Member standing", OBJECTED, "-# Only for staff."]
	except Exception as e :
		# Only the kind of error: the text of a database error quotes who it is about.
		logging.error(f"Member standing in {guild.id} can't be worked out: {type(e).__name__}")
		return ["### Member standing", "This couldn't be read right now."]
	if standing is None :
		return []
	lines = [f"### Member standing: {standing.title}", *(f"**{name}:** {value}" for name, value in standing.breakdown())]
	if standing.bans and guild.get_member(banwatch.BOT_ID) is not None :
		lines.append("-# Banwatch's `/lookup` has the details of those bans.")
	return [*lines, FOOTER]


async def press_standing(interaction: discord.Interaction, ticket: Tickets) -> None :
	"""The Standing button on a ticket. The answer is private, also in a thread with the member in it."""
	check_available()
	if not may_see(interaction.user, interaction.guild, ticket.opener_id, interaction.channel) :
		raise Refused("Only staff who can see members' cases can use this button, and not about themselves.")
	await interaction.response.defer(ephemeral=True, thinking=True)
	lines = await standing_lines(interaction.user, interaction.guild, ticket.opener_id, interaction.channel)
	# Without a mention of the member: staff who copy it into a modmail thread would add them to it.
	await interaction.followup.send(view=CaseLayout([f"Member ID: `{ticket.opener_id}`", *lines]), ephemeral=True,
	                                allowed_mentions=discord.AllowedMentions.none())


TicketControls.add_action("standing", press_standing)
