"""Reads a web address that someone typed, without letting it reach the bot's own network (section 10, item 10-2).

	response = await fetch("https://example.com/feed.xml")     # raises FetchError, whose text is for whoever asked

Use this for every address that comes from a server: feeds now, outbound webhooks (roadmap item 56) later. What it
guarantees:

- Only http and https, on ports 80 and 443, without a name or password in the address.
- Only addresses on the public internet. is_public() decides, and unknown means no. It's asked twice: about every address
  a name resolves to (one bad address refuses the name), and again about the address each connection really goes to,
  right before connecting. Nothing is looked up again in between, so a name that changes its answer (DNS rebinding) or
  an oddly spelled address (`0x7f.1`, `2130706433`) gains nothing.
- Redirects are followed by hand, at most MAX_REDIRECTS, and every step goes through the same checks. A request with a
  body or an Authorization header never follows one, so a key can't end up elsewhere.
- The answer is at most `limit` bytes, counted after unpacking and also while it's still packed, and the whole thing,
  redirects included, takes at most `seconds`.
- No proxies or logins from the environment, and no cookies: every call starts clean.

The refusals don't say whether a name exists: otherwise they would map the bot's own network for whoever asks. Log a
failure without the address: a private feed's address can hold a key.
"""
import asyncio
import ipaddress
import socket
import zlib
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import aiohttp
from aiohttp.abc import AbstractResolver
from yarl import URL

from project.data import BOT_NAME

PORTS = (80, 443)
MAX_ADDRESS = 2048
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
SECONDS = 20
_REDIRECTS = (301, 302, 303, 307, 308)

# Public by the book, but not an address to call: other networks wrapped in IPv6 (6to4, Teredo), documentation, the old
# 6to4 relays, protocol assignments, and Azure's address for a machine's own settings.
_NEVER = tuple(ipaddress.ip_network(network) for network in (
	"2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20", "192.0.0.0/24", "192.88.99.0/24", "168.63.129.16/32"))
# The only part of IPv6 that's handed out for public use. This leaves out NAT64 and addresses with IPv4 inside.
_PUBLIC_V6 = ipaddress.ip_network("2000::/3")

# Looking up a name can hang and can't be cancelled, so it gets its own threads: discord.py uses the shared ones.
_LOOKUPS = ThreadPoolExecutor(max_workers=16, thread_name_prefix="feed-dns")

UNREACHABLE = "I can't reach that address, or it isn't on the public internet."


class FetchError(Exception) :
	"""An address that wasn't read. The text says why, for whoever asked."""

	def __init__(self, text: str, status: int | None = None) :
		self.status = status  # the web server's answer, if there was one
		super().__init__(text)


class Refused(FetchError) :
	"""An address the bot won't call."""


@dataclass(frozen=True)
class Response :
	"""What a web server answered: status 200, or 304 when nothing changed."""
	status: int
	url: str  # after redirects
	headers: Mapping[str, str]
	body: bytes


def is_public(address: str) -> bool :
	"""Whether this IP address is on the public internet. Anything that isn't plainly an IP address isn't."""
	try :
		ip = ipaddress.ip_address(address)
	except ValueError :
		return False
	if ip.version == 6 :
		if ip.ipv4_mapped is not None :  # ::ffff:127.0.0.1 connects to 127.0.0.1
			return is_public(str(ip.ipv4_mapped))
		if ip not in _PUBLIC_V6 :
			return False
	return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
	                             or ip.is_unspecified) and not any(ip in network for network in _NEVER)


def check_address(address: str | URL) -> URL :
	"""The address, if the bot may call it as far as can be seen without looking up its name. Raises Refused."""
	if len(str(address)) > MAX_ADDRESS :
		raise Refused("That address is too long.")
	try :
		url = URL(address)
		scheme, host, port = url.scheme, url.host, url.port
		login = url.user is not None or url.password is not None
	except (ValueError, TypeError) :
		raise Refused("That isn't a web address.") from None
	if scheme not in ("http", "https") or not host :
		raise Refused("Only web addresses that start with `https://` or `http://` work.")
	if login :
		raise Refused("An address with a username or password in it isn't allowed.")
	if port not in PORTS :
		raise Refused("Only the normal web ports work, so leave the port out of the address.")
	# aiohttp doesn't look these up, so the resolver below never sees them.
	if (":" in host or host.replace(".", "").isdigit()) and not is_public(host) :
		raise Refused(UNREACHABLE)
	return url.with_fragment(None)


class _PublicResolver(AbstractResolver) :
	"""Looks a name up, and refuses it if any of its addresses isn't public."""

	async def resolve(self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_UNSPEC) -> list[dict] :
		try :
			found = await asyncio.get_running_loop().run_in_executor(
				_LOOKUPS, lambda : socket.getaddrinfo(host, port, family, socket.SOCK_STREAM))
		except (OSError, UnicodeError) :
			raise Refused(UNREACHABLE) from None
		if not found or not all(is_public(sockaddr[0]) for *_, sockaddr in found) :
			raise Refused(UNREACHABLE)
		return [{"hostname" : host, "host" : sockaddr[0], "port" : port, "family" : kind, "proto" : proto,
		         "flags" : socket.AI_NUMERICHOST} for kind, _, proto, _, sockaddr in found]

	async def close(self) -> None :
		pass


def _public_socket(info) -> socket.socket :
	"""Makes the socket for a connection. `info` ends with the address it connects to: the last word on it."""
	family, kind, proto, _, sockaddr = info
	if not is_public(sockaddr[0]) :
		raise Refused(UNREACHABLE)
	return socket.socket(family, kind, proto)


async def fetch(address: str, *, headers: Mapping[str, str] | None = None, data: Mapping[str, str] | None = None,
                limit: int = MAX_BYTES, seconds: float = SECONDS) -> Response :
	"""Reads an address; with `data`, sends that as a form. Answers other than 200 and 304 raise FetchError too."""
	headers = {"User-Agent" : BOT_NAME, "Accept-Encoding" : "gzip", **(headers or {})}
	private = data is not None or any(name.lower() == "authorization" for name in headers)
	try :
		async with asyncio.timeout(seconds) :
			return await _follow(check_address(address), headers, data, limit, 0 if private else MAX_REDIRECTS)
	except TimeoutError :
		raise FetchError("That website took too long to answer.") from None
	except (aiohttp.ClientError, OSError, ValueError) :
		# Without the cause: its text has the address in it.
		raise FetchError(UNREACHABLE) from None


async def _follow(url: URL, headers: dict, data: Mapping | None, limit: int, redirects: int) -> Response :
	connector = aiohttp.TCPConnector(resolver=_PublicResolver(), socket_factory=_public_socket, use_dns_cache=False,
	                                 force_close=True)
	async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
	                                 trust_env=False, timeout=aiohttp.ClientTimeout(total=None)) as session :
		for _ in range(redirects + 1) :
			async with session.request("GET" if data is None else "POST", url, headers=headers, data=data,
			                           allow_redirects=False) as response :
				if response.status in _REDIRECTS and "Location" in response.headers :
					url = check_address(url.join(URL(response.headers["Location"])))
					continue
				if response.status not in (200, 304) :
					raise FetchError(f"That website answered with error {response.status}.", response.status)
				body = await _read(response, limit) if response.status == 200 else b""
				return Response(response.status, str(url), response.headers, body)
	raise FetchError("That address keeps sending me on to another one.")


async def _read(response: aiohttp.ClientResponse, limit: int) -> bytes :
	"""The unpacked body. aiohttp isn't asked to unpack: a small answer could then become a huge one in one go."""
	too_big = FetchError("That page is too big for me to read.")
	packing = response.headers.get("Content-Encoding", "identity").strip().lower()
	if packing not in ("", "identity", "gzip", "x-gzip") :
		raise FetchError("That website sends its pages in a form I can't read.")
	if (response.content_length or 0) > limit :
		raise too_big
	unpacker = zlib.decompressobj(wbits=31) if "gzip" in packing else None
	body, received = bytearray(), 0
	async for chunk in response.content.iter_any() :
		received += len(chunk)
		if unpacker is not None :
			try :
				chunk = unpacker.decompress(chunk, limit - len(body) + 1)
			except zlib.error :
				raise FetchError("That website sent a damaged page.") from None
		body += chunk
		if received > limit or len(body) > limit :
			raise too_big
	return bytes(body)
