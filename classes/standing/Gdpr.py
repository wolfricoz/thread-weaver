"""A member's own standing for /gdpr data (section 15, runbook item 15-6): the level and everything behind it, per server.

It is worked out at that moment, the same way staff get it, for the servers where the Moderation module is on and the
member is, or that still have a case, automod hit or solve credit of theirs. There is nothing to erase. For someone who
objected there is nothing to work out either; that it's off for them is stored, and in classes/gdpr/Sources.py.
"""
import asyncio

import discord

from classes.gdpr import Pending
from classes.gdpr.Registry import Record, register_live
from classes.standing import Levels, Signals
from database.transactions.StandingTransactions import StandingTransactions


async def _standing(client: discord.Client, user_id: int) -> list[Record] :
	if await asyncio.to_thread(StandingTransactions().is_off, user_id) :
		return []
	known = await asyncio.to_thread(Signals.servers, user_id)
	records = []
	for guild in client.guilds :
		if not Levels.available(guild.id) or (guild.id not in known and guild.get_member(user_id) is None) :
			continue
		standing = await Levels.standing_of(guild, user_id)
		if standing is not None :
			facts = "; ".join(f"{name}: {value}" for name, value in standing.breakdown())
			records.append(Record(f"{standing.title}. {facts}", guild.id))
	return records


register_live("Member standing", _standing, lambda : not Pending.is_pending(Levels.FEATURE),
              on_removal="Nothing is deleted, because this isn't stored: it's worked out from the data above whenever staff look "
                         "at it. Data that is deleted no longer counts.")
