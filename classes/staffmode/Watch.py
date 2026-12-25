"""Everything of staff mode that has to be looked at again and again: tasks/StaffModeTask.py runs this every minute, and
modules/StaffMode.py once per server at the start. Also for servers where the module is off."""
import logging
from collections.abc import Awaitable, Callable

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.staffmode import Approvals, ApproverGuards, Protected, Sessions, StrictMode
from database.transactions.StaffModeTransactions import StaffModeTransactions

# In this order: first whoever has too much, then the rest.
CHECKS: list[Callable[[discord.Guild], Awaitable[None]]] = [
	Sessions.sweep,
	ApproverGuards.sweep,
	Approvals.sweep,
	StrictMode.sweep,
	Protected.sweep,  # after that one: a channel that comes back gets its old permissions
]


async def look(guild: discord.Guild) -> None :
	"""Runs every check for a server. One that fails is logged, and the others go on."""
	if guild.unavailable or guild.me is None :
		return
	for check in CHECKS :
		try :
			await check(guild)
		except Exception as e :
			logging.error(f"Staff mode: {check.__module__}.{check.__name__} failed in {guild.id}: {type(e).__name__}",
			              exc_info=not isinstance(e, SQLAlchemyError))


async def look_everywhere(get_guild: Callable[[int], discord.Guild | None]) -> None :
	for server_id in StaffModeTransactions().servers() :
		if guild := get_guild(server_id) :
			await look(guild)
