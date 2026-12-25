"""The welcome message when the bot joins a server (runbook item 11-4), posted the way Banwatch does it: in the first text
channel where the bot can write, or else in a DM to the server owner.

Anyone can see it there, but only members with Manage Server can use its buttons, and setup itself is a private message.
"""
import logging

import discord
from discord_py_utilities.permissions import find_first_accessible_text_channel

from classes.kernel.Queue import Queue
from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.permissions.Roles import safe_name
from views.v2.OnboardingLayout import OnboardingLayout


def welcome(guild: discord.Guild) -> None :
	"""Queues the welcome message for a server the bot has just joined."""
	Queue().add(deliver(guild))


async def deliver(guild: discord.Guild) -> bool :
	"""Returns whether it could be delivered. Never raises because of Discord."""
	channel = find_first_accessible_text_channel(guild)
	if channel is not None :
		try :
			await channel.send(view=OnboardingLayout())
			return True
		except DISCORD_ERRORS as e :
			logging.info(f"Couldn't post the welcome message in {channel.id} of {guild.id}: {type(e).__name__}")
	try :
		owner = guild.owner or await guild.fetch_member(guild.owner_id)
		await owner.send(f"Thank you for adding me to **{safe_name(guild.name)}**! I couldn't post my welcome message there: I need "
		                 f"**View Channel** and **Send Messages** in at least one text channel, such as one for your staff. After "
		                 f"that, run `/setup` in the server, and I ask what I need step by step.")
		return True
	except DISCORD_ERRORS as e :
		logging.warning(f"Couldn't deliver the welcome message of {guild.id} anywhere: {type(e).__name__}")
		return False
