from fastapi import APIRouter

router = APIRouter()


# Liveness check for uptime monitors. Kept from the old api/example.py, whose other route was a placeholder.
@router.get("/status")
async def status() :
	return {"status" : "ok"}
