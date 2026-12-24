"""The spam-bot check: the same image with the same text, several times in a few minutes, over all channels together
(section 03, runbook item 03-7). That is what a compromised account or spam bot does, so it means a timeout at once,
every copy gone, and an alert for staff with buttons (views/moderation/SpamBotAlert.py).

Images are the same when their files are (SHA-256), so a new name doesn't help. A file is only downloaded once enough
messages of a member have the same text and images of the same size, and what is kept is in memory, for the window.
"""
import asyncio
import hashlib
import logging
from dataclasses import dataclass, field, replace
from datetime import timedelta

import discord

from classes.automod.rules import Hit, Number, Rule, rule_type
from classes.automod.rules.counters import Counted, take_others, Window
from classes.logging import entries
from classes.tickets.common import is_private_ticket
from data.enums.AutoMod import Action

IMAGES = ("png", "jpg", "jpeg", "gif", "webp", "bmp", "avif", "heic", "jfif")
# Bigger files aren't downloaded: images of the same size in bytes and pixels, with the same text, are taken as the same.
MAX_BYTES = 8_000_000
TIMEOUT = 15


@dataclass
class Copy :
	"""The images of one message."""
	images: list[discord.Attachment] = field(repr=False)
	fingerprint: tuple | None = None


@dataclass(frozen=True)
class Evidence :
	"""What the alert shows."""
	channel_ids: tuple[int, ...]
	copies: int
	image: tuple[str, bytes] | None = field(repr=False)


def _extension(image: discord.Attachment) -> str :
	return image.filename.lower().rpartition(".")[2]


def _is_image(attachment: discord.Attachment) -> bool :
	return (attachment.content_type or "").startswith("image/") or _extension(attachment) in IMAGES


async def _read(image: discord.Attachment) -> bytes | None :
	"""The file, or None if it's too big or Discord doesn't give it (any more)."""
	if image.size > MAX_BYTES :
		return None
	try :
		return await asyncio.wait_for(image.read(use_cached=True), TIMEOUT)
	except (discord.HTTPException, asyncio.TimeoutError, OSError) as e :
		logging.info(f"An image for the spam-bot check could not be read: {type(e).__name__}")
		return None


async def _fingerprint(copy: Copy) -> tuple[tuple, bytes | None] :
	"""The hashes of a message's images, and the content of the first. A file that can't be read has None as its hash."""
	files = await asyncio.gather(*(_read(image) for image in copy.images))
	hashes = await asyncio.to_thread(lambda : [hashlib.sha256(data).hexdigest() if data is not None else None for data in files])
	return tuple(sorted(hashes, key=str)), files[0]


def _same(one: tuple, other: tuple) -> bool :
	"""Whether two messages have the same images. What couldn't be read counts as the same: size and text already are."""
	return None in one or None in other or one == other


@rule_type
class SpamBot(Rule) :
	"""The same image with the same text several times."""
	kind = "spam_bot"
	label = "Spam bots"
	help = "Members who post the same image with the same text several times, as hacked accounts and spam bots do."
	says = "Posted the same image and text several times, the last one"
	action = Action.TIMEOUT
	duration = timedelta(days=1)
	fields = (Number("copies", "Copies", "This many times the same image and text...", 3, 2, 20),
	          Number("minutes", "Minutes", "...within this many minutes, in all channels together.", 10, 1, 60))

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.window = Window(self.settings["minutes"] * 60)
		self.burst = self.window.seconds

	def check(self, seen) -> Hit | None :
		if not seen.counts :
			return None
		images = [attachment for attachment in seen.attachments if _is_image(attachment)]
		if not images :
			return None
		sizes = tuple(sorted((image.size, image.width or 0, image.height or 0) for image in images))
		counted = self.window.add((seen.author_id, hash(seen.flat), sizes), seen.message, Copy(images))
		return Hit(data=counted) if len(counted) >= self.settings["copies"] else None

	async def confirm(self, seen, hit) -> Hit | None :
		counted: list[Counted] = hit.data
		image = None
		for one in counted :
			if one.data.fingerprint is None or one is counted[-1] :
				one.data.fingerprint, image = await _fingerprint(one.data)
		last = counted[-1].data
		same = [one for one in counted if _same(one.data.fingerprint, last.fingerprint)]
		if len(same) < self.settings["copies"] :
			return None
		shown = (f"SPOILER_image.{_extension(last.images[0])}", image) if image and _extension(last.images[0]) in IMAGES else None
		channels = tuple(dict.fromkeys(one.channel_id for one in same))
		return Hit(f"{self.settings['copies']} copies in {self.settings['minutes']} minutes", take_others(same),
		           Evidence(channels, len(same), shown))

	def entry(self, seen, hit, done) :
		"""The alert, once per spree. Later copies get the usual entry."""
		if done.repeat :
			return None
		from views.moderation.SpamBotAlert import buttons  # it needs the cases, which need half the bot
		evidence, text, guild = hit.data, seen.text, seen.message.guild
		if any(is_private_ticket(guild, channel_id) for channel_id in evidence.channel_ids) :
			evidence, text = replace(evidence, image=None), "(not shown, because it was also posted in a private ticket)"
		return entries.spam_bot(seen.message.author.id, evidence, text, done,
		                        buttons(seen.message.author.id, done.case.case if done.case else None))
