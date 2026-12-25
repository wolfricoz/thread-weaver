"""How many bans Banwatch knows for someone (section 15, runbook item 15-5). Based on AgeVerifier's classes/banwatch.py.

It asks GET {BANWATCH_URL}/bans/count/{user ID} with the shared secret BANWATCH_TOKEN as X-Auth-Token. Banwatch answers
{"bans": number} and nothing else: no servers and no reasons. It applies its own rules for what may be shown.

A slow or failing Banwatch never holds anyone up: after a few seconds the answer is None, "not known". Answers stay in
memory for a few minutes, so opening a screen twice asks once. Who was asked about is never logged: errors are logged by
their kind only, because their text can hold the address with the user ID (classes/sentry_privacy.py takes it out of
Sentry's own trail of requests).

Ask for it through classes/standing/Levels.bans_of(), which checks that the server wants it.
"""
import asyncio
import json
import logging
import os

import aiohttp

# Banwatch's application ID, as in its public invite link: to see whether it is in a server.
BOT_ID = 1047697525349564436
TIMEOUT_SECONDS = 3
KEEP_SECONDS, KEEP_FAILURE_SECONDS = 300, 60

_answers: dict[int, int | None] = {}


def reset() -> None :
	"""Forgets the answers. For tests."""
	_answers.clear()


class BanWatch :
	"""Asks Banwatch for a number of bans."""

	# Read on use, not at import, so it doesn't matter whether .env was loaded before this module.
	@property
	def url(self) -> str | None :
		return os.getenv("BANWATCH_URL")

	@property
	def auth_token(self) -> str | None :
		return os.getenv("BANWATCH_TOKEN")

	@property
	def connected(self) -> bool :
		"""Whether whoever runs the bot filled in where Banwatch is."""
		return bool(self.url and self.auth_token)

	def urlbuilder(self, path) :
		return f"{self.url.rstrip('/')}/{path.lstrip('/')}"

	async def fetchBanCount(self, user_id: int) -> int | None :
		"""The number of bans, or None if it isn't known."""
		if not self.connected :
			logging.warning("BANWATCH_URL or BANWATCH_TOKEN is not set, skipping the ban count")
			return None
		user_id = int(user_id)
		if user_id not in _answers :
			count = await self._ask(user_id)
			_answers[user_id] = count
			asyncio.get_running_loop().call_later(KEEP_FAILURE_SECONDS if count is None else KEEP_SECONDS,
			                                      _answers.pop, user_id, None)
			return count
		return _answers[user_id]

	async def _ask(self, user_id: int) -> int | None :
		try :
			async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)) as session :
				# Not following redirects: aiohttp would send the token along to wherever they lead.
				async with session.get(self.urlbuilder(f"bans/count/{user_id}"), headers={"X-Auth-Token" : self.auth_token},
				                       allow_redirects=False) as response :
					if response.status != 200 :
						logging.warning(f"Banwatch returned {response.status} for a ban count")
						return None
					data = await response.json()
			if isinstance(data, str) :
				data = json.loads(data)
			bans = data.get("bans")
			return bans if type(bans) is int and bans >= 0 else None
		except Exception as e :
			logging.warning(f"Could not get a ban count from Banwatch: {type(e).__name__}")
			return None
