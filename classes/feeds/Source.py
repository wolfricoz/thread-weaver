"""What every feed source has in common (section 10, item 10-3). The sources are in classes/feeds/sources/.

A source turns what someone typed into an address, and that address into items. To add one: subclass Source, and add it
to SOURCES in classes/feeds/sources/__init__.py.

Everything in an item was written by strangers. item() is the only way to make one: it takes out HTML, line breaks and
invisible characters, caps the length, and drops links that aren't plain web links. Escaping Discord's formatting is
left to classes/feeds/Posting.py, because it depends on where the text goes.
"""
import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from yarl import URL

from classes.feeds.SafeFetch import FetchError
from classes.templating import fit

MAX_TITLE, MAX_AUTHOR, MAX_LINK = 250, 100, 1000
_TAG = re.compile(r"<[a-zA-Z/!][^<>]*>")


class SourceDown(FetchError) :
	"""The service itself doesn't answer. That says nothing about one feed, so it doesn't count against it."""


@dataclass(frozen=True)
class Item :
	"""One video, stream, post or article. Make it with item()."""
	id: str  # a hash: that's all that is stored about an item
	title: str
	link: str | None = None
	author: str | None = None
	time: datetime | None = None  # with a time zone
	image: str | None = None


@dataclass(frozen=True)
class Batch :
	"""What one check found: the newest items first, and what to send along with the next check."""
	items: tuple[Item, ...] = ()
	etag: str | None = None
	last_modified: str | None = None


@dataclass(frozen=True)
class Wanted :
	"""An address to check, with what the last check returned."""
	address: str
	etag: str | None = None
	last_modified: str | None = None


@dataclass(frozen=True)
class Found :
	"""What someone's link or handle turned out to be, with what is there now."""
	address: str
	name: str
	batch: Batch


def one_line(text: object, room: int) -> str :
	"""Text without HTML, line breaks and invisible characters, cut to `room`."""
	text = html.unescape(_TAG.sub(" ", str(text or "")[:20_000]))
	# Cc, Cf, Cs: control characters, the ones that turn the reading direction around, halves of a character.
	text = "".join(" " if c.isspace() else c for c in text if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
	return fit(" ".join(text.split()), room)


def web_link(link: object) -> str | None :
	"""The link if it's a plain web link, in a form that can't break out of a Discord link. None otherwise."""
	try :
		url = URL(str(link or "").strip())
		if url.scheme not in ("http", "https") or not url.host or url.user is not None or url.password is not None :
			return None
		cleaned = re.sub(r"[()<>\[\]|\\`*\s]", lambda found : f"%{ord(found.group()):02X}", str(url))
	except (ValueError, TypeError) :
		return None
	return cleaned if len(cleaned) <= MAX_LINK else None


def item(key: object, title: object, link: object = None, author: object = None, time: datetime | None = None,
         image: object = None) -> Item :
	"""`key` is what tells this item from the others in the feed, for as long as it exists."""
	return Item(hashlib.sha256(str(key).encode("utf-8", "replace")).hexdigest()[:16],
	            one_line(title, MAX_TITLE) or "New post", web_link(link), one_line(author, MAX_AUTHOR) or None, time,
	            web_link(image))


class Source :
	"""One kind of feed. See the top of this file."""
	name = ""  # stored with each feed
	label = ""
	hint = ""  # what to type, for whoever typed something else
	# How many addresses fit in one check.
	together = 1
	# True for something that's on or off, such as a live stream: posted only when the last check saw it off. Its etag is
	# LIVE while it's on.
	live = False

	def problem(self) -> str | None :
		"""Why this source can't be used now, or None."""
		return None

	def host(self, address: str) -> str :
		"""Which website an address is read from, so that one website isn't asked for too much at once."""
		return URL(address).host or ""

	async def resolve(self, text: str) -> Found :
		"""Turns a link or handle into an address, and reads it once. Raises FetchError."""
		raise NotImplementedError

	async def read(self, wanted: list[Wanted]) -> dict[str, Batch | None] :
		"""What is at these addresses, at most `together` of them. None: nothing changed. Raises FetchError."""
		return {one.address : await self.read_one(one) for one in wanted}

	async def read_one(self, wanted: Wanted) -> Batch | None :
		raise NotImplementedError


LIVE = "live"
