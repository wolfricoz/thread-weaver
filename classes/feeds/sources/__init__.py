"""Every feed source, by the name that's stored with a feed. See classes/feeds/Source.py."""
from classes.feeds.Source import Source

SOURCES: dict[str, Source] = {source.name : source for source in ()}
