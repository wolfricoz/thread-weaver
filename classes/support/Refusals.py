"""Refusals that a command answers in more detail than a text, and the dashboard as a sentence (runbook item 11-3).

	need(channel, ["view_channel", "send_messages"], "fill the starboard")     # in the shared function
	except Refused as refused : await tell(interaction, refused)               # in the command

A command shows missing permissions as PermissionNotice's explanation; the API answers with the text.
"""
import discord
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import Refused
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice, humanize_permission


class MissingPermissions(Refused) :
	"""The bot misses permissions in a channel that a feature needs."""

	def __init__(self, channel, missing: list[str], purpose: str) :
		names = ", ".join(humanize_permission(permission) for permission in missing)
		super().__init__(f"I need these permissions in {channel.mention} to {purpose}: {names}.")
		self.channel, self.missing, self.purpose = channel, missing, purpose


def need(channel, permissions: list[str], purpose: str) -> None :
	"""Refuses if the bot doesn't have these permissions in the channel."""
	if missing := check_missing_channel_permissions(channel, permissions) :
		raise MissingPermissions(channel, missing, purpose)


async def tell(interaction: discord.Interaction, refused: Refused) -> None :
	"""Answers a command that was refused."""
	if isinstance(refused, MissingPermissions) :
		await PermissionNotice.respond(interaction, missing=refused.missing, channel=refused.channel, purpose=refused.purpose)
	else :
		await say(interaction, str(refused))
