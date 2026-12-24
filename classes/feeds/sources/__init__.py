"""Every feed source, by the name that's stored with a feed. See classes/feeds/Source.py."""
from classes.feeds.Source import Source
from classes.feeds.sources.Bluesky import Bluesky
from classes.feeds.sources.Rss import Rss
from classes.feeds.sources.Twitch import Twitch
from classes.feeds.sources.YouTube import YouTube

SOURCES: dict[str, Source] = {source.name : source for source in (Rss(), YouTube(), Bluesky(), Twitch())}
