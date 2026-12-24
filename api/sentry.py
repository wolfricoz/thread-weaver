from fastapi import APIRouter, Request

from api.auth.auth import Auth

router = APIRouter()


# Raises an error on purpose, to check that errors reach Sentry. Behind the API token so nobody else can flood
# Sentry with test errors.
@router.get("/sentry-debug")
async def trigger_error(request: Request) :
	await Auth(request).verify()
	division_by_zero = 1 / 0
