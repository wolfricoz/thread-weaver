"""Saved embeds for the dashboard (runbook item 06-4): what `/embed` does, through the same functions.

An embed is a dict in Discord's own shape; classes/automation/Embeds.py describes it and checks it, for both.
A refused embed answers 422 with every problem in one text.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from api.auth.auth import Auth
from api.helpers.dashboard import find_guild, queue_change_log
from classes.automation import Embeds
from classes.automation.Embeds import Gone, InUse, NameTaken
from classes.automation.common import Refused
from classes.automation.context import MESSAGE_PLACEHOLDERS
from database.database import SavedEmbeds
from database.transactions.EmbedTransactions import EmbedTransactions

router = APIRouter()


class NewEmbed(BaseModel) :
	"""The body for a new embed."""
	name: str
	embed: dict


def as_data(row: SavedEmbeds) -> dict :
	return {"id" : str(row.id), "name" : row.name, "embed" : row.data, "updated_at" : row.updated_at.isoformat(),
	        "used_by" : Embeds.used_by(row.server_id, row.id)}


def refuse(refused: Refused) -> HTTPException :
	status = 404 if isinstance(refused, Gone) else 409 if isinstance(refused, (NameTaken, InUse)) else 422
	return HTTPException(status_code=status, detail=str(refused))


def require_guild(request: Request, guildid: int) :
	guild = find_guild(request, guildid)
	if not guild :
		raise HTTPException(status_code=404, detail="Guild not found")
	return guild


def require_embed(guildid: int, embedid: int) -> SavedEmbeds :
	"""Only the server's own embeds: an ID from another server doesn't exist here."""
	row = EmbedTransactions().get(guildid, embedid) if embedid < 2 ** 63 else None
	if row is None :
		raise HTTPException(status_code=404, detail="Embed not found")
	return row


@router.get("/embeds/{guildid}")
async def list_embeds(request: Request, guildid: int) :
	"""The server's saved embeds, with the limits and placeholders the editor needs."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	require_guild(request, guildid)
	return {"embeds" : [as_data(row) for row in EmbedTransactions().for_server(guildid)],
	        "limits" : Embeds.LIMITS, "placeholders" : MESSAGE_PLACEHOLDERS}


@router.post("/embeds/{guildid}", status_code=201)
async def create_embed(request: Request, guildid: int, new: NewEmbed, user_name: str = "dashboard_api") :
	"""Saves a new embed."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = require_guild(request, guildid)
	try :
		row = Embeds.create(guildid, new.name, new.embed, created_by=None)
	except Refused as refused :
		raise refuse(refused) from None
	queue_change_log(guild, {f"embed {row.name}" : "added"}, user_name)
	return as_data(row)


@router.put("/embeds/{guildid}/{embedid}")
async def change_embed(request: Request, guildid: int, embedid: int, embed: dict, user_name: str = "dashboard_api") :
	"""Replaces a saved embed. The body is the whole embed."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = require_guild(request, guildid)
	require_embed(guildid, embedid)
	try :
		row = Embeds.change(guildid, embedid, embed)
	except Refused as refused :
		raise refuse(refused) from None
	queue_change_log(guild, {f"embed {row.name}" : "changed"}, user_name)
	return as_data(row)


@router.delete("/embeds/{guildid}/{embedid}")
async def delete_embed(request: Request, guildid: int, embedid: int, user_name: str = "dashboard_api") :
	"""Deletes a saved embed. Answers 409 while a feature still uses it."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)

	guild = require_guild(request, guildid)
	row = require_embed(guildid, embedid)
	try :
		Embeds.delete(guildid, embedid)
	except Refused as refused :
		raise refuse(refused) from None
	queue_change_log(guild, {f"embed {row.name}" : None}, user_name)
	return {"message" : f"Embed {row.name} deleted"}
