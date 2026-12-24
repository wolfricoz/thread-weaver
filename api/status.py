"""Status routes. /ping is AgeVerifier's, except that it asks for the API token like every other new route."""
import asyncio

from fastapi import APIRouter, HTTPException, Request

from api.auth.auth import Auth
from classes.kernel.Queue import Queue
from database.transactions.DatabaseTransactions import DatabaseTransactions

router = APIRouter()


# Liveness check for uptime monitors. Kept from the old api/example.py, whose other route was a placeholder.
@router.get("/status")
async def status() :
	return {"status" : "ok"}


@router.post("/ping")
async def ping(request: Request) :
	"""Whether the database answers, and how much work is queued."""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)
	database = await asyncio.to_thread(DatabaseTransactions().ping_db)
	q = Queue()
	return {
		"status"                : database,
		"high_priority_queue"   : len(q.high_priority_queue),
		"normal_priority_queue" : len(q.normal_priority_queue),
		"low_priority_queue"    : len(q.low_priority_queue),
	}
