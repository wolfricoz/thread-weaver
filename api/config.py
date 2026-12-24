"""Config routes for the dashboard: AgeVerifier's api/config.py (overhaul item 11-1), with the same paths and answers.

The dashboard writes settings straight to the `config` table and then calls these, so the bot reloads its cache.
Differences: the /example route is left out, the change log goes through the queue, and what this bot doesn't have yet
(automatic setup) says so; see api/helpers/dashboard.py.
"""
import logging

from fastapi import APIRouter, HTTPException, Request

from api.auth.auth import Auth
from api.helpers.dashboard import find_guild, queue_change_log, queue_permission_check, require_guild_data, \
	start_auto_setup
from classes import configsetup
from classes.kernel.ConfigData import ConfigData

router = APIRouter()

logger = logging.getLogger(__name__)


@router.post("/config/refresh/{guildid}")
async def refresh_config(request: Request, guildid: int) :
	"""Reloads one server's settings after the dashboard changed them."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	logger.info("Website Request: Reload Config")
	ConfigData().load_guild(guildid)
	return {"message" : f"Config refreshed for {guildid}"}


@router.post("/config/{guildid}/autosetup")
async def auto_setup(request: Request, guildid: int) :
	"""Starts automatic setup; answers 501 until this bot has one (item 11-4)."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = find_guild(request, guildid)
	if not guild :
		# Not AgeVerifier's 200: the dashboard reads any 200 from this route as "setup has started".
		raise HTTPException(status_code=404, detail="Guild not found")
	return start_auto_setup(guild)


@router.post("/config/{guildid}/permissioncheck")
async def permission_check(request: Request, guildid: int) :
	"""Runs the permission check and reports in Discord."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = find_guild(request, guildid)
	if not guild :
		return {"message" : "Guild not found"}
	require_guild_data(guild)
	return {"message" : queue_permission_check(guild)}


@router.get("/config/{guildid}/permissions")
async def permission_audit(request: Request, guildid: int, user_id: int | None = None) :
	"""The same check as /permissioncheck, returned to the dashboard instead of posted in Discord. With `user_id`, the
	Discord user who is looking, it has every channel they can see; without it, only those that all of its users can see."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = find_guild(request, guildid)
	if not guild :
		raise HTTPException(status_code=404, detail="Guild not found")
	require_guild_data(guild)
	return configsetup.audit_permissions(guild, user_id)


@router.post("/config/{guildid}/changes/log")
async def log_config_changes(request: Request, guildid: int, changes: dict, user_name: str = "dashboard_api") :
	"""Posts what someone changed on the dashboard in the server's config change log."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	# The dashboard writes config straight to the database, so reload here as well, before logging: the log toggle
	# and channel are then read at their new values.
	logger.info("Website Request: Reload Config (config change)")
	ConfigData().load_guild(guildid)

	guild = find_guild(request, guildid)
	if not guild :
		return {"message" : "Guild not found"}
	if not changes :
		return {"message" : "No changes to log"}
	queue_change_log(guild, changes, user_name)
	return {"message" : f"Configuration changes for {guild.name} queued for the change log"}
