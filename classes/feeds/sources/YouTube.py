"""YouTube uploads, through the feed that every channel has (section 10, item 10-3).

Off unless whoever runs the bot sets FEEDS_YOUTUBE=TRUE. The feed needs no key, but as of December 2026 YouTube's terms
only allow automated access to search engines and to those with written permission, and its robots.txt names this feed.
Its official ways are the YouTube Data API (with a key) and push notifications.

A failed check doesn't count against the feed: this feed is known to answer "not found" for hours and then work again.
"""
import re

from yarl import URL

from classes.feeds.SafeFetch import FetchError
from classes.feeds.Source import Batch, Found, Source, SourceDown, Wanted, one_line
from classes.feeds.sources.Rss import feed_link, read_feed, read_page, refuse_domain
from data.env.loader import env

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id="
MAX_PAGE = 4_000_000
_CHANNEL = re.compile(r"\bUC[\w-]{22}(?![\w-])")
_HANDLE = re.compile(r"@[\w.·-]{3,30}")


class YouTube(Source) :
	"""The uploads of a YouTube channel."""
	name, label = "youtube", "YouTube"
	hint = "Give me the channel's link, such as `https://www.youtube.com/@name`, or its `@name`."

	def problem(self) -> str | None :
		return None if str(env("FEEDS_YOUTUBE", "")).upper() == "TRUE" else "YouTube is switched off for this bot."

	async def resolve(self, text: str) -> Found :
		channel = _CHANNEL.search(text) or _CHANNEL.search(await self._feed_of(text))
		if channel is None :
			raise FetchError("I can't find that channel. On its page, pick *Share channel*, then *Copy channel ID*, and give me "
			                 "that.")
		address = f"{FEED}{channel.group()}"
		title, batch = await read_feed(await read_page(address))
		return Found(address, title or one_line(text, 100), batch)

	async def _feed_of(self, text: str) -> str :
		"""The feed that the channel's page links to."""
		text = text.strip()
		if _HANDLE.fullmatch(text) :
			text = f"https://www.youtube.com/{text}"
		try :
			url = URL(text if "://" in text else f"https://{text}")
		except ValueError :
			raise FetchError(self.hint) from None
		if url.host not in ("youtube.com", "www.youtube.com", "m.youtube.com") or len(url.path) < 2 :
			raise FetchError(self.hint)
		return feed_link(await read_page(f"https://www.youtube.com{url.raw_path}", limit=MAX_PAGE)) or ""

	async def read_one(self, wanted: Wanted) -> Batch | None :
		try :
			page = await read_page(wanted.address, wanted)
		except FetchError as error :
			raise SourceDown(str(error), error.status) from None
		return None if page.status == 304 else (await read_feed(page))[1]


refuse_domain("youtube.com", YouTube().problem)
