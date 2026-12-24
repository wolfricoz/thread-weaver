"""A Bluesky profile's posts, through its public API that needs no login (section 10, item 10-3).

Replies and reposts are left out. Profiles that asked not to be shown to people without an account are refused, and so
is everything they post later: nobody has to log in to Bluesky to read a Discord channel. Bluesky asks apps to respect
that. A post with a content warning is shown without its picture.
"""
import json
import re
from datetime import datetime
from urllib.parse import urlencode

from classes.feeds.SafeFetch import FetchError, fetch
from classes.feeds.Source import Batch, Found, Item, Source, SourceDown, Wanted, item

API = "https://public.api.bsky.app/xrpc/"
POSTS = 30
_PROFILE = re.compile(r"(?:https?://)?(?:www\.)?bsky\.app/profile/([^/?#\s]+)", re.IGNORECASE)
_HANDLE = re.compile(r"(?:[a-z0-9-]{1,63}\.)+[a-z][a-z0-9-]*", re.IGNORECASE)
_DID = re.compile(r"did:[a-z]+:[\w.:%-]{1,200}")


class Bluesky(Source) :
	"""The posts of a Bluesky profile."""
	name, label = "bluesky", "Bluesky"
	hint = "Give me the profile's link or its handle, such as `name.bsky.social`."

	def host(self, address: str) -> str :
		return "public.api.bsky.app"

	async def resolve(self, text: str) -> Found :
		found = _PROFILE.match(text.strip())
		actor = found.group(1) if found else text.strip().removeprefix("@")
		if not _HANDLE.fullmatch(actor) and not _DID.fullmatch(actor) :
			raise FetchError(self.hint)
		profile = await _get("app.bsky.actor.getProfile", actor=actor)
		_check_public(profile)
		if not _DID.fullmatch(str(profile.get("did"))) :
			raise SourceDown("Bluesky gave an answer I don't understand. Try again later.")
		# The handle can change; this can't.
		return Found(profile["did"], f"@{profile.get('handle') or actor}"[:100], await self.read_one(Wanted(profile["did"])))

	async def read_one(self, wanted: Wanted) -> Batch :
		feed = await _get("app.bsky.feed.getAuthorFeed", actor=wanted.address, limit=POSTS, filter="posts_no_replies")
		posts = [entry.get("post") or {} for entry in feed.get("feed") or () if not entry.get("reason")]
		for post in posts :
			_check_public(post.get("author") or {})
		return Batch(tuple(_item(post) for post in posts if post.get("uri")))


async def _get(method: str, **parameters) -> dict :
	try :
		answer = json.loads((await fetch(f"{API}{method}?{urlencode(parameters)}")).body)
	except FetchError as error :
		if error.status in (400, 404) :
			raise FetchError("Bluesky doesn't know that profile, or it's no longer there.", error.status) from None
		raise SourceDown("Bluesky doesn't answer now. Try again later.", error.status) from None
	except ValueError :
		answer = None
	if not isinstance(answer, dict) :
		raise SourceDown("Bluesky gave an answer I don't understand. Try again later.")
	return answer


def _labels(thing: dict) -> set[str] :
	return {label.get("val") for label in thing.get("labels") or () if not label.get("neg")}


def _check_public(profile: dict) -> None :
	if "!no-unauthenticated" in _labels(profile) :
		raise FetchError("This profile only wants to be shown to people who are logged in to Bluesky.")


def _item(post: dict) -> Item :
	author, record, embed = post.get("author") or {}, post.get("record") or {}, post.get("embed") or {}
	embed = embed.get("media") or embed  # a quote with pictures
	handle = author.get("handle")
	where = handle if handle and handle != "handle.invalid" else author.get("did")
	try :
		# Not the post's own date, which its author can make up.
		time = datetime.fromisoformat(post["indexedAt"])
		time = time if time.tzinfo else None
	except (KeyError, TypeError, ValueError) :
		time = None
	images = embed.get("images") or ()
	image = None if _labels(post) else images[0].get("fullsize") if images else embed.get("thumbnail")
	return item(post["uri"], record.get("text") or "Posted a picture or video",
	            f"https://bsky.app/profile/{where}/post/{post['uri'].rsplit('/', 1)[-1]}",
	            f"{author.get('displayName') or handle} (@{handle})", time, image)
