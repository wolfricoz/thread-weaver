"""The placeholders every editable message shares (section 06, runbook item 06-1). classes/templating.py fills them in.

The names are AgeVerifier's, so a server running both bots learns one set. A feature adds its own on top:

	{**member_context(member, guild), "boosts" : guild.premium_subscription_count}

Pings. Member and server names can't mention anyone: `@everyone` or a role mention in a name comes out as plain text.
A feature that adds a value a member wrote (a title, a reason, an answer) does the same with
discord.utils.escape_mentions(). Send the result with allowed_mentions=member_mentions(member), or
AllowedMentions.none() if nobody should be pinged: that also covers mentions typed in the template itself.

Formatting in a name (`_`, `*`) is left alone, as in AgeVerifier: embed titles and footers would show the backslashes.
"""
import discord
from discord.utils import escape_mentions

# Name -> what it stands for, for help texts and the dashboard. member_context() fills in exactly these.
MESSAGE_PLACEHOLDERS = {
	"user"         : "The member, as a mention",
	"user_name"    : "The member's username",
	"user_id"      : "The member's Discord ID",
	"server"       : "The server's name",
	"member_count" : "How many members the server has",
}


def member_context(member: discord.abc.User, guild: discord.Guild) -> dict :
	"""The shared placeholders for a message about this member in this server. A User works too, for someone who left."""
	return {
		"user"         : member.mention,
		"user_name"    : lambda : escape_mentions(member.name),
		"user_id"      : member.id,
		"server"       : lambda : escape_mentions(guild.name),
		"member_count" : lambda : guild.member_count or 0,
	}


def member_mentions(member: discord.abc.User) -> discord.AllowedMentions :
	"""Lets a message ping this member and nobody else: no roles, no @everyone, no other members."""
	return discord.AllowedMentions(everyone=False, roles=False, users=[member], replied_user=False)
