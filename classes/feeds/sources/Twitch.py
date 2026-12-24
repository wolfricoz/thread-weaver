"""Twitch: a post when a channel goes live (section 10, item 10-3).

Needs the key of a free Twitch app, from the environment: TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET. Without them this
source can't be picked. The bot trades the key for a token, which is kept in memory only. Neither is ever logged.

One call checks up to 100 channels. Whether a post is needed is decided in classes/feeds/Poller.py: only when a channel
goes from offline to live.
"""
import json
import logging
import re
import time
from datetime import datetime
from urllib.parse import urlencode

from classes.feeds.SafeFetch import FetchError, fetch
from classes.feeds.Source import LIVE, Batch, Found, Item, Source, SourceDown, Wanted, item
from data.env.loader import env

API = "https://api.twitch.tv/helix/"
TOKENS = "https://id.twitch.tv/oauth2/token"
_LINK = re.compile(r"(?:https?://)?(?:(?:www|m)\.)?twitch\.tv/(\w{1,25})/?(?:[?#].*)?", re.IGNORECASE | re.ASCII)
_NAME = re.compile(r"@?(\w{1,25})", re.ASCII)


class Twitch(Source) :
	"""Live streams on Twitch."""
	name, label = "twitch", "Twitch"
	hint = "Give me the channel's link, such as `https://www.twitch.tv/name`, or its name."
	together = 100
	live = True

	def __init__(self) :
		self._token: str | None = None
		self._until = 0.0

	def problem(self) -> str | None :
		if env("TWITCH_CLIENT_ID") and env("TWITCH_CLIENT_SECRET") :
			return None
		return "Twitch isn't available: this bot has no Twitch key."

	def host(self, address: str) -> str :
		return "api.twitch.tv"

	async def resolve(self, text: str) -> Found :
		name = _LINK.fullmatch(text.strip()) or _NAME.fullmatch(text.strip())
		if name is None :
			raise FetchError(self.hint)
		name = name.group(1).lower()
		users = await self._get("users", [("login", name)])
		if not users or not str(users[0].get("id")).isdecimal() :
			raise FetchError(f"Twitch has no channel called `{name}`.")
		# The name can change; this can't.
		address = str(users[0]["id"])
		return Found(address, name, (await self.read([Wanted(address)]))[address])

	async def read(self, wanted: list[Wanted]) -> dict[str, Batch] :
		streams = await self._get("streams", [("user_id", one.address) for one in wanted] + [("first", "100")])
		live = {str(stream.get("user_id")) : stream for stream in streams if stream.get("type", LIVE) == LIVE}
		return {one.address : Batch((_item(live[one.address]),), etag=LIVE) if one.address in live else Batch()
		        for one in wanted}

	async def _get(self, what: str, parameters: list[tuple[str, str]]) -> list[dict] :
		"""One API call. A token can end before its time, so it tries once more with a new one."""
		address = f"{API}{what}?{urlencode(parameters)}"
		for last in (False, True) :
			headers = {"Client-Id" : env("TWITCH_CLIENT_ID"), "Authorization" : f"Bearer {await self._get_token()}"}
			try :
				return json.loads((await fetch(address, headers=headers)).body)["data"]
			except FetchError as error :
				if error.status == 401 and not last :
					self._token = None
					continue
				logging.warning(f"Twitch: {what} failed: {error.status or 'no answer'}")
				raise SourceDown("Twitch doesn't answer now. Try again later.", error.status) from None
			except (ValueError, KeyError, TypeError) :
				raise SourceDown("Twitch gave an answer I don't understand. Try again later.") from None

	async def _get_token(self) -> str :
		if self._token is None or time.monotonic() > self._until :
			try :
				answer = json.loads((await fetch(TOKENS, data={
					"client_id"  : env("TWITCH_CLIENT_ID"), "client_secret" : env("TWITCH_CLIENT_SECRET"),
					"grant_type" : "client_credentials"})).body)
				# A minute early, so it doesn't end on the way.
				self._token, self._until = answer["access_token"], time.monotonic() + float(answer["expires_in"]) - 60
			except FetchError as error :
				logging.warning(f"Twitch: no token: {error.status or 'no answer'}"
				                + (". Check TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET." if error.status in (400, 401, 403) else ""))
				raise SourceDown("Twitch doesn't let me in now. Try again later.", error.status) from None
			except (ValueError, KeyError, TypeError) :
				raise SourceDown("Twitch gave an answer I don't understand. Try again later.") from None
		return self._token


def _item(stream: dict) -> Item :
	name = stream.get("user_name") or stream.get("user_login")
	try :
		started = datetime.fromisoformat(stream["started_at"])
	except (KeyError, TypeError, ValueError) :
		started = None
	picture = str(stream.get("thumbnail_url") or "").replace("{width}", "1280").replace("{height}", "720")
	return item(stream.get("id"), stream.get("title") or "Live now", f"https://www.twitch.tv/{stream.get('user_login')}",
	            name, started, f"{picture}?{stream.get('id')}" if picture else None)
