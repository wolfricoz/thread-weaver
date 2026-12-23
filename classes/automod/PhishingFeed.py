"""Domains known for phishing and scams, from public lists (section 03, runbook item 03-6).

PHISHING_FEED_URLS in the environment says which lists: one or more addresses, separated by commas. There is no
default; without it the phishing rule does nothing and says so when staff make it. tasks/PhishingFeedTask.py calls
refresh() every hour. The lists are only kept in memory, and nothing about members or servers is sent.

A list is plain text (a domain per line, or a hosts file) or JSON (an array of domains, or an object with one in
"domains"). If a list can't be fetched or has no domains in it, its last good version stays in use. A whole address
with a path is skipped: it says something about one page, not about the domain.
"""
import asyncio
import json
import logging
import re
from urllib.parse import urlsplit

import aiohttp

from classes.automod.rules.text import as_domain, listed
from data.env.loader import env

TIMEOUT = aiohttp.ClientTimeout(total=60)
MAX_BYTES = 32 * 1024 * 1024
# Never taken from a list: a mistake there would punish people for ordinary links. These are domains many people post,
# and domains where anyone can have a site; a list can still name one of those sites.
NEVER = frozenset("""
	discord.com discord.gg discordapp.com discordapp.net discord.gift discord.new discord.media discordstatus.com
	google.com youtube.com youtu.be goo.gl gmail.com microsoft.com live.com office.com apple.com icloud.com amazon.com
	github.com github.io githubusercontent.com gitlab.com gitlab.io bitbucket.org steamcommunity.com steampowered.com
	epicgames.com roblox.com minecraft.net twitch.tv twitter.com x.com t.co facebook.com instagram.com tiktok.com
	reddit.com redd.it wikipedia.org tenor.com giphy.com imgur.com spotify.com soundcloud.com netflix.com paypal.com
	patreon.com ko-fi.com bit.ly tinyurl.com is.gd dropbox.com medium.com wordpress.com blogspot.com weebly.com wix.com
	wixsite.com webflow.io tumblr.com notion.site pages.dev workers.dev r2.dev vercel.app netlify.app web.app
	firebaseapp.com herokuapp.com onrender.com glitch.me repl.co replit.app surge.sh fly.dev azurewebsites.net
	windows.net cloudfront.net amazonaws.com appspot.com co.uk com.br com.au com.tr co.jp co.in
""".split())

_lists: dict[str, frozenset[str]] = {}


def sources() -> list[str] :
	return [url.strip() for url in (env("PHISHING_FEED_URLS") or "").split(",") if url.strip()]


def size() -> int :
	return sum(map(len, _lists.values()))


def match(name: str) -> str | None :
	"""The listed domain that covers this one, or None."""
	return next((found for domains in _lists.values() if (found := listed(name, domains))), None)


async def refresh() -> bool :
	"""Fetches every list. True if they all worked; one that didn't keeps its last version."""
	urls = sources()
	for gone in _lists.keys() - set(urls) :
		del _lists[gone]
	if not urls :
		return True
	async with aiohttp.ClientSession(timeout=TIMEOUT) as session :
		return all(await asyncio.gather(*(_refresh(session, url) for url in urls)))


async def _refresh(session: aiohttp.ClientSession, url: str) -> bool :
	where = urlsplit(url).hostname  # the rest of the address could hold a key
	try :
		domains = await asyncio.to_thread(parse, await _fetch(session, url))
	except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e :
		logging.warning(f"Phishing list from {where} could not be refreshed, keeping {len(_lists.get(url, ()))} domains: "
		                f"{type(e).__name__}")
		return False
	_lists[url] = domains
	logging.info(f"Phishing list from {where}: {len(domains)} domains")
	return True


async def _fetch(session: aiohttp.ClientSession, url: str) -> bytes :
	async with session.get(url) as response :
		response.raise_for_status()
		content = bytearray()
		async for chunk in response.content.iter_chunked(65536) :
			content += chunk
			if len(content) > MAX_BYTES :
				raise ValueError("the list is too big")
		return bytes(content)


def parse(content: bytes) -> frozenset[str] :
	"""The domains in a list. Raises ValueError if there are none, as in an error page. Slow for a long list."""
	text = content.decode("utf-8-sig", errors="replace").strip()
	if text.startswith(("[", "{")) :
		data = json.loads(text)
		entries = data.get("domains") if isinstance(data, dict) else data
		entries = [entry for entry in entries if isinstance(entry, str)] if isinstance(entries, list) else []
	else :
		if text.startswith("<") :
			raise ValueError("a web page")
		lines = (re.split(r"\s*#|^!", line, maxsplit=1)[0].split() for line in text.splitlines())
		entries = [parts[-1] for parts in lines if len(parts) == 1 or len(parts) == 2 and parts[0] in ("0.0.0.0", "127.0.0.1")]
	domains = frozenset(name for entry in entries if (name := _domain(entry))) - NEVER
	if not domains :
		raise ValueError("no domains in it")
	return domains


def _domain(entry: str) -> str | None :
	rest = re.sub(r"^https?://", "", entry.strip(), flags=re.IGNORECASE).rstrip("/")
	name = None if "/" in rest or "?" in rest else as_domain(rest)
	# An IP address such as 0.0.0.0 in a hosts file isn't a domain.
	return None if name is None or name.rpartition(".")[2].isdecimal() else name
