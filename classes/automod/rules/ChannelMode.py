"""Channels for one kind of message: only media, or only text. Threads under a message are free, so people can talk
about it there. In a forum it's about the message that starts a post."""
import discord

from classes.automod.rules import Hit, Rule, rule_type
from classes.automod.rules.text import listed

GIFS = frozenset(("tenor.com", "giphy.com", "klipy.com"))


class ChannelMode(Rule) :
	"""Base for a rule about what a channel is for."""
	for_channels = True

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.channels = frozenset(self.settings.get("channels", ()))

	def check(self, seen) -> Hit | None :
		channel = seen.message.channel
		starts_post = isinstance(channel, discord.Thread) and channel.id == seen.message.id and \
			channel.parent_id in self.channels
		return Hit() if (channel.id in self.channels or starts_post) and self.wrong(seen) else None

	def wrong(self, seen) -> bool :
		raise NotImplementedError


@rule_type
class MediaOnly(ChannelMode) :
	"""Only messages with a file or link."""
	kind = "media_only"
	label = "Media-only channels"
	help = "Messages without a file or link, in the channels you choose. Threads there are free."
	says = "Posted text in a media-only channel"

	def wrong(self, seen) -> bool :
		return not seen.attachments and not seen.links


@rule_type
class TextOnly(ChannelMode) :
	"""Only messages without files, stickers and GIFs."""
	kind = "text_only"
	label = "Text-only channels"
	help = "Messages with a file, sticker or GIF, in the channels you choose. Threads there are free."
	says = "Posted media in a text-only channel"

	def wrong(self, seen) -> bool :
		return bool(seen.attachments or seen.message.stickers or any(listed(name, GIFS) for name in seen.links))
