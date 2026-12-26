"""Tests for the feed sources (classes/feeds/sources/, overhaul item 10-3).

Each source turns a link into an address and that address into items, from sample answers written by hand. Nothing is
fetched: `Web` stands in for the internet, behind the real check of each address.
"""
import asyncio
import json
import os
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl

import feedparser.api
from multidict import CIMultiDict

from classes.feeds import SafeFetch
from classes.feeds.SafeFetch import FetchError, Response
from classes.feeds.Source import LIVE, SourceDown, Wanted
from classes.feeds.sources import SOURCES
from classes.feeds.sources.Twitch import API, TOKENS, Twitch

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Book &amp; News</title><link>https://blog.example/</link>
<item><title><![CDATA[<b>Second</b> post &amp; more]]></title><link>https://blog.example/2</link>
  <guid isPermaLink="false">id-2</guid><dc:creator>Ann</dc:creator>
  <pubDate>Wed, 23 Dec 2026 10:00:00 +0100</pubDate><media:thumbnail url="https://blog.example/2.jpg"/></item>
<item><title>First post&nbsp;ever</title><link>/1</link><guid>https://blog.example/1</guid>
  <pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate>
  <enclosure url="https://blog.example/1.png" type="image/png" length="1"/></item>
</channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom blog</title>
<entry><id>tag:1</id><title type="html">Hi &lt;i&gt;you&lt;/i&gt;</title><link href="https://a.example/1"/>
<updated>2026-12-23T10:00:00Z</updated><author><name>Bo</name></author></entry></feed>"""
RDF = """<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/">
<channel rdf:about="https://r.example"><title>Old style</title></channel>
<item rdf:about="https://r.example/1"><title>One</title><link>https://r.example/1</link></item></rdf:RDF>"""
CHANNEL = "UC" + "a1-_" * 5 + "xy"
YOUTUBE_FEED = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}"
YOUTUBE = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
 xmlns="http://www.w3.org/2005/Atom"><link rel="self" href="{YOUTUBE_FEED}"/><id>yt:channel:a</id>
<title>Book Channel</title><author><name>Book Channel</name></author>
<entry><id>yt:video:abc</id><yt:videoId>abc</yt:videoId><title>My video</title>
<link rel="alternate" href="https://www.youtube.com/watch?v=abc"/><author><name>Book Channel</name></author>
<published>2026-12-20T15:00:00+00:00</published><updated>2026-12-21T15:00:00+00:00</updated>
<media:group><media:title>My video</media:title>
<media:thumbnail url="https://i.ytimg.com/vi/abc/hqdefault.jpg" width="480" height="360"/></media:group></entry></feed>"""
DID = "did:plc:abc123"
AUTHOR = {"did" : DID, "handle" : "ann.bsky.social", "displayName" : "Ann", "labels" : []}


def post(key, text="Hi", **more) -> dict :
	return {"uri" : f"at://{DID}/app.bsky.feed.post/{key}", "author" : AUTHOR, "indexedAt" : "2026-12-23T10:00:00.000Z",
	        "record" : {"text" : text, "createdAt" : "1999-01-01T00:00:00Z"}, "labels" : [], **more}


def stream(user, number, name="ann") -> dict :
	return {"id" : str(number), "user_id" : str(user), "user_login" : name, "user_name" : name.title(), "type" : "live",
	        "title" : "Reading *live*", "started_at" : "2026-12-23T10:00:00Z", "game_name" : "Books",
	        "thumbnail_url" : f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{name}-{{width}}x{{height}}.jpg"}


class Web :
	"""Answers requests from a table: text, bytes, JSON, a status, or a function that returns one."""

	def __init__(self) :
		self.pages, self.asked = {}, []

	async def __call__(self, url, headers, data, limit, redirects) -> Response :
		self.asked.append((url, headers, data, redirects))
		page = self.pages.get(str(url.with_query(None)), self.pages.get(str(url), 404))
		answer, sent = page if isinstance(page, tuple) else (page, {})
		answer = answer(url) if callable(answer) else answer
		if isinstance(answer, int) and answer != 304 :
			raise FetchError(f"That website answered with error {answer}.", answer)
		body = (b"" if answer == 304 else answer if isinstance(answer, bytes) else
		        (answer if isinstance(answer, str) else json.dumps(answer)).encode())
		return Response(304 if answer == 304 else 200, sent.pop("url", str(url)), CIMultiDict(sent), body)

	def paths(self) -> list[str] :
		return [url.path for url, *_ in self.asked]


class SourceCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		self.web = Web()
		self.enterContext(patch.object(SafeFetch, "_follow", self.web))
		self.enterContext(patch.dict(os.environ, {"FEEDS_YOUTUBE" : "TRUE", "TWITCH_CLIENT_ID" : "", "TWITCH_CLIENT_SECRET" : ""}))

	async def refused(self, action, kind=FetchError) -> str :
		with self.assertRaises(kind) as raised :
			await action
		return str(raised.exception)


class TestRss(SourceCase) :
	address = "https://blog.example/feed"

	def setUp(self) :
		super().setUp()
		self.source = SOURCES["rss"]

	async def read(self, page) :
		self.web.pages[self.address] = page
		return (await self.source.read([Wanted(self.address)]))[self.address]

	async def test_rss(self) :
		self.web.pages[self.address] = (RSS, {"ETag" : '"5"', "Last-Modified" : "Wed"})
		found = await self.source.resolve("blog.example/feed")
		self.assertEqual((found.address, found.name, found.batch.etag, found.batch.last_modified),
		                 (self.address, "Book & News", '"5"', "Wed"))
		second, first = found.batch.items
		self.assertEqual((second.title, second.link, second.author, second.time, second.image),
		                 ("Second post & more", "https://blog.example/2", "Ann",
		                  datetime(2026, 12, 23, 9, tzinfo=timezone.utc), "https://blog.example/2.jpg"))
		self.assertEqual((first.title, first.link, first.image),
		                 ("First post ever", "https://blog.example/1", "https://blog.example/1.png"))

	async def test_atom_and_the_oldest_rss(self) :
		one, = (await self.read(ATOM)).items
		self.assertEqual((one.title, one.link, one.author), ("Hi you", "https://a.example/1", "Bo"))
		one, = (await self.read(RDF)).items
		self.assertEqual((one.title, one.link, one.time), ("One", "https://r.example/1", None))

	async def test_an_id_stays_the_same(self) :
		first = (await self.read(RSS)).items
		changed = (await self.read(RSS.replace("Second", "Edited").replace("blog.example/2<", "blog.example/2?x<"))).items
		self.assertEqual([i.id for i in first], [i.id for i in changed])
		self.assertEqual(len({i.id for i in first}), 2)

	async def test_newest_first_whatever_the_order(self) :
		head, *items = RSS.replace("</channel></rss>", "").split("<item>")
		page = f"{head}<item>{items[1]}<item>{items[0]}</channel></rss>"
		self.assertEqual([i.title for i in (await self.read(page)).items], ["Second post & more", "First post ever"])

	async def test_asks_whether_it_changed(self) :
		self.web.pages[self.address] = 304
		answer = await self.source.read([Wanted(self.address, '"5"', "Wed")])
		self.assertEqual(answer, {self.address : None})
		headers = self.web.asked[0][1]
		self.assertEqual((headers["If-None-Match"], headers["If-Modified-Since"], headers["User-Agent"]),
		                 ('"5"', "Wed", "Community Weaver"))

	async def test_a_page_that_links_to_its_feed(self) :
		self.web.pages["https://blog.example"] = self.web.pages["https://blog.example/"] = (
			'<!DOCTYPE html><html><head><link rel="stylesheet" href="/x.css"><link rel=alternate type="text/html" href="/nl">'
			'<link href="/feed?a=1&amp;b=2" type="application/rss+xml" rel="alternate"></head>')
		self.web.pages[self.address] = RSS
		self.assertEqual((await self.source.resolve("https://blog.example")).address, f"{self.address}?a=1&b=2")

	async def test_not_a_feed(self) :
		for page in ("<!DOCTYPE html><html><p>Hi", "Hello", "", '{"a": 1}', "<html><body/></html>", "<svg/>", b"\xff\xd8\xff\x00") :
			self.web.pages[self.address] = page
			with self.subTest(page) :
				self.assertIn("feed", await self.refused(self.source.resolve(self.address)))

	async def test_other_encodings(self) :
		text = "<rss version='2.0'><channel><item><title>Café 你</title><guid>1</guid></item></channel></rss>"
		for encoding, sent in (("utf-8", {}), ("utf-16", {}), ("utf-8-sig", {}),
		                       ("gb18030", {"Content-Type" : "text/xml; charset=GB18030"})) :
			with self.subTest(encoding) :
				self.assertEqual((await self.read((text.encode(encoding), sent))).items[0].title, "Café 你")
		text = f"<?xml version='1.0' encoding='iso-8859-1'?>{text}".replace(" 你", "")
		self.assertEqual((await self.read((text.encode("latin-1"), {"Content-Type" : "text/xml; charset=utf-8"}))).items[0].title,
		                 "Café")
		for encoding in ("zlib", "idna", "punycode", "unicode_escape", "nonsense", "undefined") :
			with self.subTest(encoding) :
				page = f"<?xml version='1.0' encoding='{encoding}'?><rss version='2.0'><channel><title>a</title></channel></rss>"
				self.assertEqual((await self.read(page)).items, ())

	async def test_sloppy_feeds(self) :
		"""Control characters, HTML entities, an old doctype, and comments in front."""
		page = ('<!-- <rss> --><!DOCTYPE rss PUBLIC "-//Netscape Communications//DTD RSS 0.91//EN" '
		        '"http://my.netscape.com/publish/formats/rss-0.91.dtd"><rss version="0.91"><channel>'
		        '<item><title>A\x08B&eacute;&rarr;&amp;</title><link>https://x.example/?a=1&amp;b=2</link></item></channel></rss>')
		one, = (await self.read(page)).items
		self.assertEqual((one.title, one.link), ("ABé→&", "https://x.example/?a=1&b=2"))

	async def test_long_texts_are_cut(self) :
		"""An article in full is no problem, and it isn't kept."""
		page = RSS.replace("<guid>", f"<description>{'&lt;p&gt;Long ' * 50_000}</description><guid>")
		self.assertEqual([i.title for i in (await self.read(page)).items], ["Second post & more", "First post ever"])

	async def test_reddit_and_youtube_are_not_normal_feeds(self) :
		for address in ("https://www.reddit.com/r/books/.rss", "reddit.com/r/books.rss", "https://old.reddit.com./r/x/.rss") :
			self.assertIn("Reddit ended its feeds", await self.refused(self.source.resolve(address)))
		with patch.dict(os.environ, {"FEEDS_YOUTUBE" : ""}) :
			self.assertIn("switched off", await self.refused(self.source.resolve(YOUTUBE_FEED)))
			self.assertEqual(self.web.asked, [])
			self.web.pages[self.address] = (YOUTUBE, {"url" : YOUTUBE_FEED})  # through a redirect
			self.assertIn("switched off", await self.refused(self.source.resolve(self.address)))
		self.web.pages["https://notreddit.com/feed"] = RSS
		await self.source.resolve("https://notreddit.com/feed")

	async def test_internal_addresses(self) :
		for address in ("http://127.0.0.1/feed", "localhost:5432", "file:///etc/passwd", "http://[::1]/", "feed://10.0.0.1/") :
			await self.refused(self.source.resolve(address))
		self.web.pages["https://blog.example"] = '<html><link rel="alternate" type="application/rss+xml" href="http://10.0.0.1/">'
		await self.refused(self.source.resolve("https://blog.example"), SafeFetch.Refused)


class TestHostileFeeds(SourceCase) :
	"""Pages made to hurt: they're refused or read, quickly, and never reach feedparser's slow parts."""
	address = "https://evil.example/feed"

	def setUp(self) :
		super().setUp()
		# feedparser's second parser takes anything, slowly. Only valid XML gets that far, so it's never needed.
		self.enterContext(patch.object(feedparser.api, "LooseFeedParser", side_effect=AssertionError("used the loose parser")))

	async def read(self, page) :
		self.web.pages[self.address] = page
		started = time.monotonic()
		try :
			return (await SOURCES["rss"].read([Wanted(self.address)]))[self.address]
		except FetchError as error :
			return error
		finally :
			self.assertLess(time.monotonic() - started, 20, "it would take hours")

	async def test_entities(self) :
		levels = "".join(f'<!ENTITY a{n + 1} "{f"&a{n};" * 10}">' for n in range(9))
		bomb = f'<!DOCTYPE rss [<!ENTITY a0 "lol">{levels}]><rss version="2.0"><channel><title>&a9;</title></channel></rss>'
		long = f'<!DOCTYPE rss [<!ENTITY a "{"x" * 100_000}">]><rss version="2.0"><channel><title>{"&a;" * 5000}</title></channel></rss>'
		secret = Path(__file__).as_uri()
		file = f'<!DOCTYPE rss [<!ENTITY f SYSTEM "{secret}">]><rss version="2.0"><channel><item><title>&f;</title></item></channel></rss>'
		outside = f'<!DOCTYPE rss [<!ENTITY % p SYSTEM "{secret}"> %p;]><rss version="2.0"><channel/></rss>'
		for page in (bomb, long, file, outside) :
			for encoding in ("utf-8", "utf-16") :
				with self.subTest(page[:60], encoding=encoding) :
					self.assertIsInstance(await self.read(page.encode(encoding)), FetchError)

	async def test_a_page_that_is_a_file_name_or_an_address(self) :
		"""feedparser opens those itself when it's given plain text."""
		with patch("builtins.open", side_effect=AssertionError("opened a file")), patch.object(
				feedparser.api.http, "get", side_effect=AssertionError("fetched something")) :
			for page in (__file__, "http://127.0.0.1/", ".env", "file:///etc/passwd") :
				self.assertIsInstance(await self.read(page), FetchError)
			self.assertEqual(len((await self.read(RSS)).items), 2)

	async def test_two_megabytes_of_trouble(self) :
		size = 1_900_000
		feed = "<rss version='2.0'><channel><title>x</title></channel></rss>"
		pages = {
			"line breaks first" : "\n" * size + feed,
			"after the declaration" : '<?xml version="1.0"?>' + "\n" * size + feed,
			"a long declaration" : "<?xml " + "encoding='" * (size // 10) + feed,
			"doctypes" : "\n<!DOCTYPE a" * (size // 11) + feed,
			"entities" : "\n<!ENTITY a" * (size // 11) + feed,
			"ampersands" : "&a" * (size // 2),
			"open tags" : "<a>" * (size // 3),
			"empty tags" : "<rss>" + "<a/>" * (size // 4) + "</rss>",
			"link tags" : "<!doctype html>" + "<link alternate " * (size // 16),
			"attributes" : "<!doctype html>" + f"<link alternate {'a' * 980}>" * (size // 1000),
			"a long title" : f"<rss version='2.0'><channel><item><title>{'<![CDATA[<a ]]>' * (size // 15)}</title></item></channel></rss>",
			"a long date" : f"<rss version='2.0'><channel><item><title>a</title><pubDate>{'1 ' * (size // 2)}</pubDate></item></channel></rss>",
			"a long author" : f"<rss version='2.0'><channel><item><title>a</title><author>{'a' * size}</author></item></channel></rss>",
			"long authors" : f"<rss version='2.0'><channel>{f'<item><author>{"a" * 990}</author></item>' * 1800}</channel></rss>",
			"a long attribute" : f"<rss version='2.0'><channel><item><link href='{'a/' * (size // 2)}'/></item></channel></rss>",
			"namespaces" : f"<rss version='2.0'>{''.join(f'<a{n} xmlns:n{n}=\'u{n}\'/>' for n in range(60_000))}</rss>",
			"many items" : f"<rss version='2.0'><channel>{'<item><title>a</title></item>' * 30_000}</channel></rss>",
		}
		for name, page in pages.items() :
			with self.subTest(name) :
				await self.read(page)
		self.web.pages[self.address] = pages["attributes"]
		started = time.monotonic()
		await self.refused(SOURCES["rss"].resolve(self.address))
		self.assertLess(time.monotonic() - started, 20, "it would take hours")

	async def test_feedparser_trips_over_it(self) :
		page = RSS.replace("<rss ", '<rss xmlns:gml="http://www.opengis.net/gml" ').replace("<guid>", "<gml:pos>1 2</gml:pos><guid>")
		self.assertIn("mistakes", str(await self.read(page)))

	async def test_invalid_xml(self) :
		for page in ("<rss><channel>", "<rss><a></b></rss>", "<rss><x:a/></rss>", "<rss a=1/>", "<rss>a & b</rss>", "<rss/><rss/>") :
			self.assertIn("mistakes", str(await self.read(page)), page)

	async def test_the_bot_goes_on_while_a_big_feed_is_read(self) :
		item = "<item><title>Some title</title><guid>{}</guid><pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate></item>"
		reading = asyncio.create_task(self.read(
			f"<rss version='2.0'><channel>{''.join(item.format(n) for n in range(15_000))}</channel></rss>"))
		longest, last = 0, time.monotonic()
		while not reading.done() :
			await asyncio.sleep(0.01)
			longest, last = max(longest, time.monotonic() - last), time.monotonic()
		self.assertEqual(len((await reading).items), 500)
		self.assertLess(longest, 1)


class TestYouTube(SourceCase) :

	def setUp(self) :
		super().setUp()
		self.source = SOURCES["youtube"]
		self.web.pages[YOUTUBE_FEED.split("?")[0]] = YOUTUBE

	async def test_off_unless_the_bot_owner_switches_it_on(self) :
		self.assertIsNone(self.source.problem())
		for value in ("", "FALSE", "no") :
			with patch.dict(os.environ, {"FEEDS_YOUTUBE" : value}) :
				self.assertIn("switched off", self.source.problem())

	async def test_a_channel_link(self) :
		for text in (f"https://www.youtube.com/channel/{CHANNEL}", CHANNEL, YOUTUBE_FEED) :
			found = await self.source.resolve(text)
			self.assertEqual((found.address, found.name), (YOUTUBE_FEED, "Book Channel"))
		video, = found.batch.items
		self.assertEqual((video.title, video.link, video.author, video.image, video.time),
		                 ("My video", "https://www.youtube.com/watch?v=abc", "Book Channel",
		                  "https://i.ytimg.com/vi/abc/hqdefault.jpg", datetime(2026, 12, 20, 15, tzinfo=timezone.utc)))

	async def test_a_handle(self) :
		self.web.pages["https://www.youtube.com/@books"] = self.web.pages["https://www.youtube.com/c/Books"] = (
			f'<!DOCTYPE html><html><link rel="alternate" type="application/rss+xml" title="RSS" href="{YOUTUBE_FEED}">')
		for text in ("@books", "youtube.com/@books", "https://m.youtube.com/@books?si=1", "https://www.youtube.com/c/Books") :
			self.assertEqual((await self.source.resolve(text)).address, YOUTUBE_FEED)

	async def test_something_else(self) :
		self.web.pages["https://www.youtube.com/@consent"] = "<!DOCTYPE html><html>Before you continue"
		for text in ("https://example.com/@books", "books and more", "", "https://youtube.com", "@consent", "http://[") :
			await self.refused(self.source.resolve(text))

	async def test_a_failed_check_never_counts(self) :
		for status in (404, 429, 500) :
			self.web.pages[YOUTUBE_FEED.split("?")[0]] = status
			await self.refused(self.source.read([Wanted(YOUTUBE_FEED)]), SourceDown)


class TestBluesky(SourceCase) :
	profile, feed = (f"https://public.api.bsky.app/xrpc/app.bsky.{name}" for name in ("actor.getProfile", "feed.getAuthorFeed"))

	def setUp(self) :
		super().setUp()
		self.source = SOURCES["bluesky"]
		self.web.pages[self.profile] = AUTHOR
		self.web.pages[self.feed] = {"feed" : [{"post" : post("k1")}]}

	async def items(self) :
		return (await self.source.read([Wanted(DID)]))[DID].items

	async def test_a_profile(self) :
		for text in ("ann.bsky.social", "@ann.bsky.social", "https://bsky.app/profile/ann.bsky.social", DID,
		             f"bsky.app/profile/{DID}/post/1") :
			found = await self.source.resolve(text)
			self.assertEqual((found.address, found.name, len(found.batch.items)), (DID, "@ann.bsky.social", 1))
		asked = dict(parse_qsl(self.web.asked[1][0].query_string))
		self.assertEqual((asked["actor"], asked["filter"]), (DID, "posts_no_replies"))
		self.assertNotIn("Authorization", self.web.asked[1][1])
		for text in ("ann", "", "https://example.com/ann", "ann bsky", "a@b.example") :
			await self.refused(self.source.resolve(text))

	async def test_posts(self) :
		pictures = {"$type" : "app.bsky.embed.images#view", "images" : [{"thumb" : "https://cdn.example/t", "fullsize" : "https://cdn.example/f"}]}
		self.web.pages[self.feed] = {"feed" : [
			{"post" : post("k3", "Look\nhere", embed=pictures)},
			{"post" : post("k2", "", embed={"$type" : "app.bsky.embed.recordWithMedia#view", "media" : pictures})},
			{"post" : post("k9", "Not mine"), "reason" : {"$type" : "app.bsky.feed.defs#reasonRepost"}},
			{"post" : post("k1", embed=pictures, labels=[{"val" : "graphic-media"}])}]}
		three, two, one = await self.items()
		self.assertEqual((three.title, three.link, three.author, three.image, three.time),
		                 ("Look here", "https://bsky.app/profile/ann.bsky.social/post/k3", "Ann (@ann.bsky.social)",
		                  "https://cdn.example/f", datetime(2026, 12, 23, 10, tzinfo=timezone.utc)))
		self.assertEqual((two.title, two.image), ("Posted a picture or video", "https://cdn.example/f"))
		self.assertIsNone(one.image, "it has a content warning")

	async def test_people_who_only_want_to_be_seen_by_members(self) :
		hidden = {**AUTHOR, "labels" : [{"val" : "!no-unauthenticated", "src" : DID}]}
		self.web.pages[self.profile] = hidden
		self.assertIn("logged in", await self.refused(self.source.resolve("ann.bsky.social")))
		self.web.pages[self.feed] = {"feed" : [{"post" : post("k1", author=hidden)}]}
		self.assertIn("logged in", await self.refused(self.items()))

	async def test_errors(self) :
		for status, kind in ((400, FetchError), (404, FetchError), (429, SourceDown), (502, SourceDown)) :
			self.web.pages[self.feed] = status
			with self.assertRaises(FetchError) as raised :
				await self.items()
			self.assertIs(type(raised.exception), kind)
		for answer in ("not json", "[]", "null") :
			self.web.pages[self.feed] = answer
			await self.refused(self.items(), SourceDown)
		self.web.pages[self.feed] = {"feed" : [{}, {"post" : {"uri" : "at://x/y/z"}}]}
		self.assertEqual(len(await self.items()), 1)


class TestTwitch(SourceCase) :

	def setUp(self) :
		super().setUp()
		self.source = Twitch()
		self.live, self.tokens = [], 0
		self.enterContext(patch.dict(os.environ, {"TWITCH_CLIENT_ID" : "my-id", "TWITCH_CLIENT_SECRET" : "my-secret"}))

		def token(_) :
			self.tokens += 1
			return {"access_token" : f"token-{self.tokens}", "expires_in" : 5000, "token_type" : "bearer"}

		self.web.pages.update({
			TOKENS          : token,
			f"{API}users"   : lambda url : {"data" : [{"id" : "11", "login" : "ann"}] if url.query["login"] == "ann" else []},
			f"{API}streams" : lambda url : {"data" : [s for s in self.live if s["user_id"] in url.query.getall("user_id")]}})

	async def test_needs_a_key(self) :
		self.assertIsNone(self.source.problem())
		for missing in ("TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET") :
			with patch.dict(os.environ, {missing : ""}) :
				self.assertIn("no Twitch key", self.source.problem())

	async def test_a_channel(self) :
		for text in ("ann", "Ann", "@ann", "twitch.tv/ann", "https://www.twitch.tv/ann/", "https://m.twitch.tv/ann?x=1") :
			found = await self.source.resolve(text)
			self.assertEqual((found.address, found.name, found.batch.items), ("11", "ann", ()))
		self.assertIn("no channel", await self.refused(self.source.resolve("nobody")))
		for text in ("", "a b", "https://example.com/ann", "twitch.tv/ann/videos", "ann&login=x", "ännie") :
			await self.refused(self.source.resolve(text))

	async def test_live(self) :
		self.live = [stream(11, 900)]
		answer = await self.source.read([Wanted("11"), Wanted("12")])
		one, = answer["11"].items
		self.assertEqual((one.title, one.link, one.author, one.image, answer["11"].etag),
		                 ("Reading *live*", "https://www.twitch.tv/ann", "Ann",
		                  "https://static-cdn.jtvnw.net/previews-ttv/live_user_ann-1280x720.jpg?900", LIVE))
		self.assertEqual((answer["12"].items, answer["12"].etag), ((), None))

	async def test_a_hundred_channels_in_one_call(self) :
		self.assertEqual(self.source.together, 100)
		await self.source.read([Wanted(str(n)) for n in range(100)])
		self.assertEqual(self.web.paths(), ["/oauth2/token", "/helix/streams"])
		self.assertEqual(len(self.web.asked[1][0].query.getall("user_id")), 100)

	async def test_the_token(self) :
		await self.source.read([Wanted("11")])
		await self.source.read([Wanted("11")])
		self.assertEqual(self.tokens, 1, "kept until it ends")
		(_, _, form, redirects), (_, headers, *_), _ = self.web.asked
		self.assertEqual((form["client_id"], form["client_secret"], form["grant_type"], redirects),
		                 ("my-id", "my-secret", "client_credentials", 0))
		self.assertEqual((headers["Client-Id"], headers["Authorization"]), ("my-id", "Bearer token-1"))
		self.source._until = 0
		await self.source.read([Wanted("11")])
		self.assertEqual(self.tokens, 2)

	async def test_a_token_that_was_withdrawn(self) :
		answers = iter([401, {"data" : []}, 401, 401])
		self.web.pages[f"{API}streams"] = lambda _ : next(answers)
		await self.source.read([Wanted("11")])
		self.assertEqual(self.tokens, 2)
		with self.assertLogs(level="WARNING") :
			await self.refused(self.source.read([Wanted("11")]), SourceDown)

	async def test_trouble_never_counts_against_a_feed_or_shows_the_key(self) :
		for address in (f"{API}streams", TOKENS) :
			for answer in (400, 403, 429, 500, "nonsense", {}, "[]") :
				with self.subTest(address=address, answer=answer), patch.dict(self.web.pages, {address : answer}) :
					self.source._token = None
					with self.assertLogs(level="WARNING") as logs :
						text = await self.refused(self.source.read([Wanted("11")]), SourceDown)
						import logging
						logging.warning("so there is at least one")
					for secret in ("my-secret", "token-", "my-id") :
						self.assertNotIn(secret, f"{text} {logs.output}")


if __name__ == "__main__" :
	unittest.main()
