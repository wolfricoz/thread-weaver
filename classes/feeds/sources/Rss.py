"""RSS and Atom: websites, blogs, podcasts, and anything else with a feed (section 10, item 10-3).

feedparser reads the feed, but never sees it as it came in: 2 MB of line breaks, or one very long author name, keep it
busy for hours, and nothing else in the bot runs meanwhile. clean() goes through the page with Python's own XML parser
first, which takes time in line with the size, and writes a new one with only elements and short texts in it. That also
refuses pages that define their own entities (the "billion laughs" trick, reading files from this machine) and pages that
aren't valid XML. feedparser gets it in a BytesIO: it would open plain text as a web address, or as a file on this machine.
"""
import asyncio
import html
import io
import re
import xml.parsers.expat
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr

import feedparser
from yarl import URL

from classes.feeds.SafeFetch import FetchError, Response, fetch
from classes.feeds.Source import Batch, Found, Item, Source, Wanted, item, one_line

ACCEPT = "application/atom+xml, application/rss+xml, application/xml;q=0.9, text/xml;q=0.9, text/html;q=0.5"
# Far more than a real feed has.
MAX_ELEMENTS, MAX_DEPTH, MAX_ENTRIES = 100_000, 100, 500
# Longer texts are cut, and longer attributes left out: nothing that is shown is this long.
MAX_TEXT = 1000
MAX_ETAG = 500

MISTAKES = "That feed has mistakes in it, so I can't read it."
NOT_A_FEED = "I can't find a feed there. Give me the address of an RSS or Atom feed."
# The only encodings that are tried: Python also knows some that take forever.
_ENCODINGS = re.compile(r"(?:utf-?(?:8|16|32)|iso-?8859|latin|cp\d|windows-|koi8|euc|shift|sjis|gb|big5|us-ascii|ascii|mac)",
                        re.IGNORECASE)
_DECLARED = re.compile(rb"""\s{0,100}<\?xml[^<>]{0,200}?encoding\s?=\s?["']([\w.:-]{1,40})["']""")
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]{1,30};)")
_XML_ENTITIES = ("amp;", "lt;", "gt;", "quot;", "apos;")
_LINK_TAG = re.compile(rb"<link\b[^<>]{0,1000}>", re.IGNORECASE)
_ATTRIBUTE = re.compile(r"""\b(rel|type|href)\s?=\s?["']([^"']*)["']""", re.IGNORECASE)

# Reading a big feed takes a moment, so it doesn't happen in the bot's own thread.
_READERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="feed-parse")

# Websites with their own rules for this: domain -> why a feed from there is refused, or None if it's fine.
_ELSEWHERE = {
	"reddit.com" : lambda : "Reddit ended its feeds in November 2026, so I can't follow it.",
}


def refuse_domain(domain: str, why) -> None :
	"""For a source with rules of its own, so nobody gets around them by giving the same address as a normal feed."""
	_ELSEWHERE[domain] = why


def check_website(address: str) -> None :
	host = (URL(address).host or "").lower().rstrip(".")
	for domain, why in _ELSEWHERE.items() :
		if (host == domain or host.endswith(f".{domain}")) and (reason := why()) :
			raise FetchError(reason)


class Rss(Source) :
	"""Any RSS or Atom feed, by its address or that of a page that links to it."""
	name, label = "rss", "RSS / Atom"
	hint = "Give me the address of the feed, or of a website that has one."

	async def resolve(self, text: str) -> Found :
		address = re.sub(r"^feed:(//)?", "", text.strip(), flags=re.IGNORECASE)
		if "://" not in address :
			address = f"https://{address}"
		page = await read_page(address)
		if is_html(page) :
			link = feed_link(page)
			if link is None :
				raise FetchError(NOT_A_FEED)
			address, page = link, await read_page(link)
		title, batch = await read_feed(page)
		return Found(address, title or URL(address).host, batch)

	async def read_one(self, wanted: Wanted) -> Batch | None :
		page = await read_page(wanted.address, wanted)
		return None if page.status == 304 else (await read_feed(page))[1]


async def read_page(address: str, wanted: Wanted | None = None, **options) -> Response :
	try :
		check_website(address)
	except ValueError :
		pass  # fetch() says what's wrong with it
	headers = {"Accept" : ACCEPT}
	if wanted and wanted.etag :
		headers["If-None-Match"] = wanted.etag
	if wanted and wanted.last_modified :
		headers["If-Modified-Since"] = wanted.last_modified
	page = await fetch(address, headers=headers, **options)
	check_website(page.url)
	return page


async def read_feed(page: Response) -> tuple[str, Batch] :
	"""The feed's name and items. Raises FetchError if it isn't one."""
	title, items = await asyncio.get_running_loop().run_in_executor(_READERS, parse, page)
	return title, Batch(items, _short(page.headers.get("ETag")), _short(page.headers.get("Last-Modified")))


def _short(header: str | None) -> str | None :
	return header if header and len(header) <= MAX_ETAG else None


# == A page that links to its feed ==

def is_html(page: Response) -> bool :
	start = page.body[:1000].lstrip().lower()
	return start.startswith((b"<!doctype html", b"<html")) or "text/html" in page.headers.get("Content-Type", "") and (
			b"<rss" not in start and b"<feed" not in start and b"<rdf" not in start)


def feed_link(page: Response) -> str | None :
	"""The feed that a web page names in its <head>."""
	tags = [tag for tag in _LINK_TAG.findall(page.body) if b"alternate" in tag.lower()]
	for tag in tags[:20] :
		found = {name.lower() : html.unescape(value) for name, value in _ATTRIBUTE.findall(tag.decode("utf-8", "replace"))}
		if found.get("type", "").lower() in ("application/rss+xml", "application/atom+xml") and found.get("href") :
			try :
				return str(URL(page.url).join(URL(found["href"].strip())))
			except ValueError :
				continue
	return None


# == The feed itself ==

def parse(page: Response) -> tuple[str, tuple[Item, ...]] :
	"""Runs in a thread of its own."""
	cleaned = clean(page)
	try :
		feed = feedparser.parse(io.BytesIO(cleaned), sanitize_html=False, resolve_relative_uris=False, response_headers={
			"content-type" : "application/xml; charset=utf-8", "content-location" : page.url})
	except Exception :  # it has bugs of its own, such as with half a map location
		raise FetchError(MISTAKES) from None
	if not feed.get("version") and not feed.entries :
		raise FetchError(NOT_A_FEED)
	items = [_item(entry) for entry in feed.entries[:MAX_ENTRIES]]
	if all(one.time for one in items) :  # most feeds start with the newest, but not all
		items.sort(key=lambda one : one.time, reverse=True)
	return one_line(feed.feed.get("title"), 100), tuple(items)


def clean(page: Response) -> bytes :
	"""The feed, written again as plain and valid XML. See the top of this file."""
	text = _NOT_XML.sub("", _decode(page))
	text = _ENTITY.sub(lambda found : found.group() if found.group(1) in _XML_ENTITIES
	                   else html.unescape(found.group()), text)
	copy = _Copy()
	try :
		copy.parser.Parse(text.encode("utf-8"), True)
	except xml.parsers.expat.ExpatError :
		raise FetchError(NOT_A_FEED if is_html(page) or b"<" not in page.body[:1000] else MISTAKES) from None
	return "".join(copy.parts).encode("utf-8")


class _Copy :
	"""Writes down what the XML parser comes across: elements, attributes and text, and nothing else."""

	def __init__(self) :
		self.parts = ['<?xml version="1.0" encoding="utf-8"?>']
		self.elements = 0
		# For each open element, its name and how much more text fits in it.
		self.open: list[list] = []
		self.namespaces: list[tuple[str, str]] = []
		# Names come as namespace, name and prefix, with a character in between that XML can't contain.
		self.parser = xml.parsers.expat.ParserCreate("utf-8", "\x01")
		self.parser.namespace_prefixes = True
		self.parser.StartNamespaceDeclHandler = lambda prefix, uri : self.namespaces.append((prefix, uri or ""))
		self.parser.StartElementHandler, self.parser.EndElementHandler = self.start, self.end
		self.parser.CharacterDataHandler = self.text
		self.parser.EntityDeclHandler = self.parser.SkippedEntityHandler = self.refuse

	@staticmethod
	def name(parts: str) -> str :
		_, *rest = parts.split("\x01") if "\x01" in parts else ("", parts)
		return ":".join(reversed(rest))

	def start(self, name: str, attributes: dict) -> None :
		self.elements += 1
		if self.elements > MAX_ELEMENTS or len(self.open) >= MAX_DEPTH :
			raise FetchError("That feed is too complicated for me to read.")
		self.open.append([self.name(name), MAX_TEXT])
		spaces = [(f"xmlns:{prefix}" if prefix else "xmlns", uri) for prefix, uri in self.namespaces]
		self.namespaces = []
		written = "".join(f" {key}={quoteattr(value)}" for key, value in (
			*spaces, *((self.name(key), value) for key, value in attributes.items() if len(value) <= MAX_TEXT)))
		self.parts.append(f"<{self.open[-1][0]}{written}>")

	def end(self, _) -> None :
		self.parts.append(f"</{self.open.pop()[0]}>")

	def text(self, text: str) -> None :
		element = self.open[-1]
		if element[1] > 0 :
			self.parts.append(escape(text[: element[1]]))
			element[1] -= len(text)

	@staticmethod
	def refuse(*_) -> None :
		raise FetchError("That feed defines its own entities, and I don't read those.")


def _decode(page: Response) -> str :
	body = page.body
	for mark, encoding in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe\0\0", "utf-32"), (b"\0\0\xfe\xff", "utf-32"),
	                       (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")) :
		if body.startswith(mark) :
			return body.decode(encoding, "replace")
	declared = _DECLARED.match(body[:500])
	served = re.search(r"charset=[\"']?([\w.:-]{1,40})", page.headers.get("Content-Type", ""), re.IGNORECASE)
	for encoding in (declared and declared.group(1).decode("ascii", "replace"), served and served.group(1)) :
		if encoding and _ENCODINGS.match(encoding) :
			try :
				return body.decode(encoding, "replace")
			except LookupError :
				continue
	return body.decode("utf-8", "replace")


def _item(entry) -> Item :
	moment = entry.get("published_parsed") or entry.get("updated_parsed")
	try :
		moment = datetime(*moment[:6], tzinfo=timezone.utc) if moment else None
	except (ValueError, OverflowError) :
		moment = None
	link, title = entry.get("link"), entry.get("title") or entry.get("summary")
	return item(entry.get("id") or link or f"{title} {entry.get('published')}", title, link, entry.get("author"), moment,
	            _image(entry))


def _image(entry) -> str | None :
	for picture in entry.get("media_thumbnail") or () :
		return picture.get("url")
	for file in [*(entry.get("media_content") or ()), *(entry.get("enclosures") or ())] :
		if file.get("medium") == "image" or (file.get("type") or "").startswith("image/") :
			return file.get("url") or file.get("href")
	return (entry.get("image") or {}).get("href")
