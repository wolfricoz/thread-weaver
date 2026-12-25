"""The file of a transcript in the server's transcript channel: posting it, and taking it or its images away again.

The message is remembered with the stored transcript (transcript_posts), so that deleting the transcript also deletes it there.
A ticket that closed more than once has more than one. Once a transcript expires, its message is forgotten: what is on
Discord then is the server's.
"""
import io
import logging
import zipfile

import discord

from classes.moderation.PunishmentDMs import DISCORD_ERRORS
from classes.tickets.TranscriptHtml import without_images
from database.database import TranscriptPosts
from database.transactions.TranscriptTransactions import TranscriptTransactions

MB = 1024 ** 2
# The biggest file the bot makes, also for servers where Discord allows more. It's in memory while it's made.
MAX_FILE = 25 * MB
# What Discord counts next to the file itself.
MARGIN = 100_000
NO_PINGS = discord.AllowedMentions.none()

Named = tuple[str, bytes]


def room_in(guild: discord.Guild) -> int :
	"""How big a file can be here."""
	return min(guild.filesize_limit, MAX_FILE) - MARGIN


def fit(name: str, html: bytes, limit: int) -> Named | None :
	"""The file as it can be sent: zipped if the text alone is too much. None if that's still too big."""
	if len(html) <= limit :
		return f"{name}.html", html
	made = io.BytesIO()
	with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as archive :
		archive.writestr(f"{name}.html", html)
	return (f"{name}.zip", made.getvalue()) if made.tell() <= limit else None


def as_file(file: Named) -> discord.File :
	return discord.File(io.BytesIO(file[1]), file[0])


class ChannelPost :
	"""A message for the transcript channel, for the queue. That logs what fails, and this shows nothing."""

	def __init__(self, channel: discord.TextChannel, number: int, text: str, html: bytes, file: Named | None, stored: bool) :
		# `html` is what the file was made of. `stored`: whether this transcript was small enough for that.
		self.channel, self.number, self.text, self.html, self.file, self.stored = channel, number, text, html, file, stored

	async def send(self) -> None :
		"""Staff can delete the transcript or its images while this waits in the queue, and while Discord answers."""
		guild, rows = self.channel.guild, TranscriptTransactions()
		before = rows.has_images(guild.id, self.number)
		if self.stored and before is None :
			return
		if before is False :
			self._drop_images()
		try :
			message = await self.channel.send(self.text, allowed_mentions=NO_PINGS, **({"file" : as_file(self.file)} if self.file else {}))
		except DISCORD_ERRORS as e :
			# A channel that changed. The transcript is stored, and staff still have the thread.
			logging.info(f"A ticket transcript could not be posted in {self.channel.id}: {type(e).__name__}")
			return
		after = rows.has_images(guild.id, self.number)
		if after is None :  # not stored, or deleted just now
			if before is not None :
				await _delete(self.channel, message.id)
			return
		rows.remember_post(guild.id, self.number, self.channel.id, message.id)
		if before and not after :
			self._drop_images()
			await _replace(self.channel, message.id, self.file)

	def _drop_images(self) -> None :
		if self.file :
			self.file = fit(f"ticket-{self.number}", without_images(self.html)[0], room_in(self.channel.guild))


async def _delete(channel: discord.TextChannel, message_id: int) -> bool :
	try :
		await channel.get_partial_message(message_id).delete()
	except discord.NotFound :
		pass
	except DISCORD_ERRORS as e :
		logging.warning(f"A transcript's message in {channel.id} could not be deleted: {type(e).__name__}")
		return False
	return True


async def _replace(channel: discord.TextChannel, message_id: int, file: Named | None) -> bool :
	"""Gives the message this file instead of the one it has. If that fails, the whole message goes."""
	if file :
		try :
			await channel.get_partial_message(message_id).edit(attachments=[as_file(file)], allowed_mentions=NO_PINGS)
			return True
		except discord.NotFound :
			return True
		except DISCORD_ERRORS as e :
			logging.info(f"A transcript's file in {channel.id} could not be replaced: {type(e).__name__}")
	return await _delete(channel, message_id)


async def take_away(guild: discord.Guild, posts: list[TranscriptPosts], instead: Named | None = None) -> list[str] :
	"""Deletes these messages, or puts another file in them. Returns links to the ones where that failed."""
	stuck = []
	for post in posts :
		channel = guild.get_channel(post.channel_id)
		if channel is None :  # deleted, and its messages with it
			continue
		if not (await _replace(channel, post.message_id, instead) if instead else await _delete(channel, post.message_id)) :
			stuck.append(f"https://discord.com/channels/{guild.id}/{post.channel_id}/{post.message_id}")
	return stuck
