"""Module switches for the dashboard (overhaul items 11-1 and 01-10): the same switch as `/modules`."""
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import StrictBool

from api.auth.auth import Auth
from api.helpers.dashboard import find_guild, queue_change_log
from api.helpers.setup import member_who_asks, readable
from classes.kernel import Modules
from classes.safety.Protected import why_not_off
from classes.utility import ChannelLocks

router = APIRouter()

logger = logging.getLogger(__name__)


def module_states(guild) -> dict :
	"""Every module and whether it is on in this server."""
	return {
		"guild"   : {"id" : str(guild.id), "name" : guild.name},
		"modules" : [{"name" : module.name, "label" : module.label, "description" : module.description,
		              "core" : module.core, "enabled" : Modules.is_enabled(guild.id, module.name)}
		             for module in Modules.REGISTRY.values()],
	}


def check_switches(switches: dict[str, bool]) -> dict[str, bool] :
	"""The switches by module name. Refuses unknown modules and core, before anything is written."""
	wanted = {name.upper() : enabled for name, enabled in switches.items()}
	allowed = {module.name for module in Modules.switchable()}
	if refused := sorted(set(wanted) - allowed) :
		raise HTTPException(status_code=422, detail=f"These modules don't exist or can't be switched: {', '.join(refused)}")
	return wanted


async def check_switching_off(guild, changed: dict[str, bool], user_id: str | None) -> None :
	"""The checks of `/modules switch`: Safety and Utility stay on while they have channels locked."""
	why = None
	if changed.get(Modules.SAFETY) is False :
		why = why_not_off(await member_who_asks(guild, user_id))
	if why is None and changed.get(Modules.UTILITY) is False :
		why = ChannelLocks.why_not_off(guild)
	if why :
		raise HTTPException(status_code=409, detail=readable(guild, why))


@router.get("/modules/{guildid}")
async def get_modules(request: Request, guildid: int) :
	"""Lists the modules and their state in one server."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = find_guild(request, guildid)
	if not guild :
		raise HTTPException(status_code=404, detail="Guild not found")
	return module_states(guild)


@router.put("/modules/{guildid}")
async def switch_modules(request: Request, guildid: int, switches: dict[str, StrictBool],
                         user_name: str = "dashboard_api", user_id: str | None = None) :
	"""Switches modules on or off, e.g. `{"FORUMS": true}`. Modules that aren't named keep their state. Switching Safety
	off also needs `user_id`, the member who is asking: with anti-nuke on, only the server owner may."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = find_guild(request, guildid)
	if not guild :
		raise HTTPException(status_code=404, detail="Guild not found")
	changed = {name : enabled for name, enabled in check_switches(switches).items()
	           if Modules.is_enabled(guildid, name) != enabled}
	await check_switching_off(guild, changed, user_id)
	for name, enabled in changed.items() :
		Modules.set_enabled(guildid, name, enabled)
	# A failed write is only logged by DatabaseTransactions.commit(), so compare with what was really stored.
	saved = {name : enabled for name, enabled in changed.items() if Modules.is_enabled(guildid, name) == enabled}
	if saved :
		queue_change_log(guild, {Modules.get(name).key : "ON" if enabled else "OFF" for name, enabled in saved.items()},
		                 user_name)
	if failed := sorted(set(changed) - set(saved)) :
		logger.error(f"Modules not saved for {guildid}: {', '.join(failed)}")
		raise HTTPException(status_code=500, detail=f"These modules could not be saved: {', '.join(failed)}")
	return module_states(guild)
