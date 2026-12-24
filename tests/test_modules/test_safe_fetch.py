"""Tests for reading addresses that staff typed (classes/feeds/SafeFetch.py, overhaul item 10-2).

Nothing here touches the internet: pages come from a web server on this machine, which the tests let through on
purpose, and names are looked up in a table.
"""
import asyncio
import gzip
import os
import socket
import time
import unittest
from unittest.mock import patch

from aiohttp import web

from classes.feeds import SafeFetch
from classes.feeds.SafeFetch import FetchError, Refused, check_address, fetch, is_public
from project.data import BOT_NAME

LOCAL = "127.0.0.1"
PUBLIC, PUBLIC_V6 = "93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"

INTERNAL = (
	"127.0.0.1", "127.8.8.8", "0.0.0.0", "0.1.2.3", "10.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.1",
	"169.254.169.254", "100.64.0.1", "100.127.255.254", "100.100.100.200", "192.0.0.192", "192.0.0.9", "192.0.2.1",
	"198.51.100.1", "203.0.113.1", "198.18.0.1", "192.88.99.1", "224.0.0.1", "239.255.255.250", "240.0.0.1",
	"255.255.255.255", "168.63.129.16",
	"::1", "::", "fe80::1", "fe80::1%eth0", "fec0::1", "fc00::1", "fd00:ec2::254", "ff02::1", "2001:db8::1", "3fff::1",
	"::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:7f00:1", "::127.0.0.1", "64:ff9b::7f00:1", "64:ff9b::a00:1",
	"64:ff9b:1::1", "2002:7f00:1::", "2002:a00:1::1", "2001:0:4136:e378:8000:63bf:3fff:fdd2", "100::1", "5f00::1",
)
# Spellings that some programs read as 127.0.0.1.
ODD_SPELLINGS = ("2130706433", "0177.0.0.1", "127.1", "0x7f000001", "0x7f.0.0.1", "017700000001", "127.0.0.1.", "", "x")


def lookups(names: dict) :
	"""Answers name lookups from a table; a list of lists gives one answer per lookup, in turn."""
	asked = []

	def getaddrinfo(host, port, *args, **kwargs) :
		asked.append(host)
		if host not in names :
			raise socket.gaierror(11001, "no such host")
		found = names[host]
		if isinstance(found[0], list) :
			found = found[min(asked.count(host), len(found)) - 1]
		return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "",
		         (a, port, 0, 0) if ":" in a else (a, port)) for a in found]

	return patch.object(SafeFetch.socket, "getaddrinfo", getaddrinfo), asked


def page(**options) :
	"""A page that answers the same every time."""
	async def answer(request) :
		return web.Response(**options)

	return answer


class TestAddresses(unittest.TestCase) :

	def test_internal_addresses(self) :
		for address in (*INTERNAL, *ODD_SPELLINGS) :
			with self.subTest(address) :
				self.assertFalse(is_public(address))

	def test_public_addresses(self) :
		for address in (PUBLIC, PUBLIC_V6, "8.8.8.8", "172.15.0.1", "172.32.0.1", "100.63.255.255", "100.128.0.1",
		                "::ffff:8.8.8.8", "2a00:1450:400e:80f::200e") :
			with self.subTest(address) :
				self.assertTrue(is_public(address))

	def test_refused_before_anything_is_looked_up(self) :
		for address in ("ftp://example.com/x", "file:///etc/passwd", "gopher://example.com", "javascript:alert(1)",
		                "//example.com/x", "example.com/feed", "", "https://", "http:///x",
		                "https://me:secret@example.com/", "https://me@example.com/", "https://:secret@example.com/",
		                "https://example.com:22/", "http://example.com:5432/", "http://example.com:99999/",
		                "http://127.0.0.1/", "http://2130706433/", "http://0177.0.0.1/", "http://127.1/", "http://[::1]/",
		                "http://[::ffff:127.0.0.1]/", "http://[fe80::1%25eth0]/", "http://169.254.169.254/latest/",
		                "http://１２７.0.0.1/", "https://example.com/" + "a" * 2048) :
			with self.subTest(address), self.assertRaises(Refused) :
				check_address(address)

	def test_normal_addresses(self) :
		for address in ("https://example.com/feed.xml", "http://example.com:80/a?b=c", "https://example.com:443/#top",
		                f"https://{PUBLIC}/", f"https://[{PUBLIC_V6}]/", "https://bücher.example/feed") :
			with self.subTest(address) :
				self.assertEqual(check_address(address).fragment, "")


class TestLookups(unittest.IsolatedAsyncioTestCase) :
	"""Names, without letting anything connect: the socket maker only writes down where it would go."""

	def setUp(self) :
		self.connected = []
		real = SafeFetch._public_socket

		def record(info) :
			real(info).close()  # refuses what it should refuse
			self.connected.append(info[-1][0])
			raise OSError("not in a test")

		self.enterContext(patch.object(SafeFetch, "_public_socket", record))

	async def try_fetch(self, url, names) :
		lookup, asked = lookups(names)
		with lookup, self.assertRaises(FetchError) as raised :
			await fetch(url)
		return raised.exception, asked

	async def test_a_name_for_an_internal_address(self) :
		for address in ("127.0.0.1", "10.1.2.3", "169.254.169.254", "::1", "fd00::1", "::ffff:10.0.0.1") :
			with self.subTest(address) :
				error, _ = await self.try_fetch("https://evil.example/", {"evil.example" : [address]})
				self.assertIsInstance(error, Refused)
		self.assertEqual(self.connected, [])

	async def test_one_bad_address_among_good_ones(self) :
		for found in ([PUBLIC, "10.0.0.1"], ["10.0.0.1", PUBLIC], [PUBLIC, PUBLIC_V6, "::1"]) :
			error, _ = await self.try_fetch("https://evil.example/", {"evil.example" : found})
			self.assertIsInstance(error, Refused)
		self.assertEqual(self.connected, [])

	async def test_odd_spellings(self) :
		"""The operating system reads 0x7f.1 as 127.0.0.1; here it's a name like any other."""
		for host in ("0x7f000001", "0x7f.1", "localhost") :
			error, _ = await self.try_fetch(f"http://{host}/", {host : [LOCAL]})
			self.assertIsInstance(error, Refused)
		self.assertEqual(self.connected, [])

	async def test_connects_to_the_address_that_was_checked(self) :
		"""DNS rebinding: the second lookup would give an internal address, but there is no second lookup."""
		_, asked = await self.try_fetch("http://rebind.example/", {"rebind.example" : [[PUBLIC], [LOCAL]]})
		self.assertEqual(asked, ["rebind.example"])
		self.assertEqual(self.connected, [PUBLIC])

	async def test_a_name_that_does_not_exist_gives_the_same_answer(self) :
		missing, _ = await self.try_fetch("http://nothere.internal/", {})
		internal, _ = await self.try_fetch("http://db.internal/", {"db.internal" : ["10.0.0.5"]})
		self.assertEqual(str(missing), str(internal))


class TestFetch(unittest.IsolatedAsyncioTestCase) :
	"""Against a web server on this machine, whose address is let through. The other rules are real."""

	async def asyncSetUp(self) :
		self.requests = []
		self.pages = {}

		async def answer(request) :
			self.requests.append(request)
			request["body"] = await request.text()
			return await self.pages[request.path](request)

		app = web.Application()
		app.router.add_route("*", "/{path:.*}", answer)
		self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.1)
		await self.runner.setup()
		site = web.TCPSite(self.runner, LOCAL, 0)
		await site.start()
		self.port = self.runner.addresses[0][1]
		self.enterContext(patch.object(SafeFetch, "PORTS", (80, 443, self.port)))
		self.enterContext(patch.object(SafeFetch, "is_public", lambda a : a == LOCAL or is_public(a)))
		self.lookup, self.asked = lookups({"feeds.example" : [LOCAL], "internal.example" : ["10.0.0.1"]})
		self.enterContext(self.lookup)

	async def asyncTearDown(self) :
		await self.runner.cleanup()

	def url(self, path="/feed", host="feeds.example") :
		return f"http://{host}:{self.port}{path}"

	async def failure(self, path="/feed", **options) -> FetchError :
		with self.assertRaises(FetchError) as raised :
			await fetch(self.url(path), **options)
		return raised.exception

	async def test_reads_a_page(self) :
		self.pages["/feed"] = page(text="<rss/>", headers={"ETag" : '"1"', "Set-Cookie" : "a=b"})
		response = await fetch(self.url(), headers={"If-None-Match" : '"0"'})
		self.assertEqual((response.status, response.body, response.headers["etag"]), (200, b"<rss/>", '"1"'))
		sent = self.requests[0].headers
		self.assertEqual((sent["User-Agent"], sent["If-None-Match"], sent["Host"]),
		                 (BOT_NAME, '"0"', f"feeds.example:{self.port}"))
		await fetch(self.url())
		self.assertNotIn("Cookie", self.requests[1].headers)

	async def test_an_address_as_numbers(self) :
		self.pages["/feed"] = page(text="hi")
		self.assertEqual((await fetch(self.url(host=LOCAL))).body, b"hi")

	async def test_nothing_changed(self) :
		self.pages["/feed"] = page(status=304)
		response = await fetch(self.url())
		self.assertEqual((response.status, response.body), (304, b""))

	async def test_errors(self) :
		for status in (400, 401, 404, 429, 500, 503) :
			self.pages["/feed"] = page(status=status, text="secret")
			error = await self.failure()
			self.assertEqual(error.status, status)
			self.assertNotIn("secret", str(error))

	async def test_the_last_check_is_on_the_connection_itself(self) :
		"""Even if a bad address slips through the look-up, no connection is made."""
		async def slipped(resolver, host, port=0, family=0) :
			return [{"hostname" : host, "host" : "127.0.0.2", "port" : port, "family" : socket.AF_INET, "proto" : 0,
			         "flags" : 0}]

		with patch.object(SafeFetch._PublicResolver, "resolve", slipped) :
			self.assertIsInstance(await self.failure(), Refused)
		self.assertEqual(self.requests, [])

	async def test_follows_redirects(self) :
		self.pages["/feed"] = page(status=301, headers={"Location" : "/moved"})
		self.pages["/moved"] = page(text="here")
		response = await fetch(self.url())
		self.assertEqual((response.body, response.url), (b"here", self.url("/moved")))

	async def test_checks_every_redirect(self) :
		self.pages["/inside"] = page(text="inside")
		for target in ("http://10.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "file:///etc/passwd",
		               "http://internal.example/", "http://me:pw@feeds.example/", "http://feeds.example:22/",
		               "http://2130706433/", "http://0x7f.1/") :
			for path in ("/feed", "/second") :  # also when it's not the first one
				self.pages["/feed"] = page(status=302, headers={"Location" : target if path == "/feed" else path})
				self.pages["/second"] = page(status=302, headers={"Location" : target})
				with self.subTest(target=target, path=path) :
					self.assertIsInstance(await self.failure(), Refused)

	async def test_too_many_redirects(self) :
		self.pages["/feed"] = page(status=302, headers={"Location" : "/feed"})
		await self.failure()
		self.assertEqual(len(self.requests), SafeFetch.MAX_REDIRECTS + 1)

	async def test_a_key_never_follows_a_redirect(self) :
		self.pages["/feed"] = page(status=307, headers={"Location" : "/other"})
		self.pages["/other"] = page(text="leaked")
		await self.failure(headers={"Authorization" : "Bearer x"})
		await self.failure(data={"client_secret" : "x"})
		self.assertEqual([r.path for r in self.requests], ["/feed", "/feed"])
		self.assertEqual(self.requests[1]["body"], "client_secret=x")

	async def test_unpacks_gzip(self) :
		self.pages["/feed"] = page(body=gzip.compress(b"<rss/>" * 50), headers={"Content-Encoding" : "gzip"})
		self.assertEqual((await fetch(self.url())).body, b"<rss/>" * 50)
		self.assertEqual(self.requests[0].headers["Accept-Encoding"], "gzip")

	async def test_too_big(self) :
		self.pages["/feed"] = page(body=b"x" * 1000)
		self.assertEqual(len((await fetch(self.url(), limit=1000)).body), 1000)
		self.assertIn("too big", str(await self.failure(limit=999)))

	async def test_a_small_page_that_unpacks_to_a_huge_one(self) :
		bomb = gzip.compress(bytes(50_000_000))
		self.assertLess(len(bomb), 100_000)
		self.pages["/feed"] = page(body=bomb, headers={"Content-Encoding" : "gzip"})
		unpacked = []

		class Unpacker :
			def __init__(self, real) :
				self.real = real

			def decompress(self, data, most) :
				unpacked.append(len(result := self.real.decompress(data, most)))
				return result

		make = SafeFetch.zlib.decompressobj
		with patch.object(SafeFetch.zlib, "decompressobj", lambda **options : Unpacker(make(**options))) :
			self.assertIn("too big", str(await self.failure()))
		self.assertLessEqual(sum(unpacked), SafeFetch.MAX_BYTES + 1)

	async def test_an_endless_page(self) :
		async def endless(request) :
			response = web.StreamResponse()  # no length, so it can't be refused up front
			await response.prepare(request)
			try :
				while True :
					await response.write(b"x" * 10_000)
			except ConnectionError :
				return response

		self.pages["/feed"] = endless
		self.assertIn("too big", str(await self.failure()))

	async def test_damaged_or_unknown_packing(self) :
		for packing in ("gzip", "br", "zstd") :
			self.pages["/feed"] = page(body=b"\x1f\x8bnonsense", headers={"Content-Encoding" : packing})
			await self.failure()

	async def test_a_slow_website(self) :
		async def drip(request) :
			response = web.StreamResponse()
			await response.prepare(request)
			try :
				while True :  # always something, never done
					await response.write(b"x")
					await asyncio.sleep(0.05)
			except ConnectionError :
				return response

		async def silent(request) :
			await asyncio.sleep(1)
			return web.Response()

		for slow in (drip, silent) :
			self.pages["/feed"] = slow
			started = time.monotonic()
			self.assertIn("too long", str(await self.failure(seconds=0.3)))
			self.assertLess(time.monotonic() - started, 2)

	async def test_ignores_proxies_and_logins_from_the_environment(self) :
		self.pages["/feed"] = page(text="direct")
		proxy = "http://127.0.0.1:9"
		with patch.dict(os.environ, {"HTTP_PROXY" : proxy, "http_proxy" : proxy, "ALL_PROXY" : proxy, "NETRC" : __file__}) :
			self.assertEqual((await fetch(self.url())).body, b"direct")

	async def test_an_error_never_quotes_the_address(self) :
		"""A private feed's address can hold a key, and these texts reach the bot's log."""
		async def hang_up(request) :
			request.transport.abort()
			return web.Response()

		self.pages["/feed"] = hang_up
		with self.assertRaises(FetchError) as raised :
			await fetch(self.url() + "?key=hunter2")
		self.assertNotIn("hunter2", repr(raised.exception))
		self.assertIsNone(raised.exception.__cause__)
