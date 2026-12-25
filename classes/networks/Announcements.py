"""Announcements in every server of a network at once (section 18, runbook item 18-3).

Written once in the home server, with other words for single servers if the sender wants that. views/networks/
AnnounceLayout.py shows a preview first. Each server picks its own channel with /network channel: no channel, no
announcement. The bot posts plain messages that ping nobody.

One announcement is one Announcement object, in memory only: nothing of it is stored or logged, except who posted one and
in how many servers. A saved embed is copied when it's picked, so what gets posted is what the sender saw.

Posting goes through the queue's low lane, one task per server and then one for the report. Each task asks again whether
the network works and the server still has the same owner. Tasks are methods, so the text is never one of their arguments:
the queue writes those to the bot's log when a task fails.
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import discord
from discord.utils import escape_mentions

from classes.automation import Embeds
from classes.automation.common import Refused, log_change_by
from classes.kernel import StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import announced
from classes.networks import Networks
from classes.networks.Networks import Paused
from classes.permissions.Roles import safe_name
from classes.support.PermissionNotice import check_missing_channel_permissions, humanize_permission
from classes.support.Refusals import need
from classes.templating import fit, render
from database.database import ServerNetworks
from database.transactions.NetworkTransactions import NetworkTransactions
from resources.configs.ConfigMapping import ConfigMapping

PERMISSIONS = ["view_channel", "send_messages"]
# What the sender can put in the text and in the embed.
PLACEHOLDERS = ("server", "member_count")

NO_CHANNEL = "No announcement channel. Pick one with `/network channel` in that server."
UNSURE = "I don't know whether it was posted. Look in the channel."

Tell = Callable[[list[str]], Awaitable[None]]


# == Each server's channel ==

def channel_id(guild_id: int) -> int | None :
	value = str(ConfigData().get_guild(guild_id).get(ConfigMapping.NETWORK_ANNOUNCE_CHANNEL) or "").strip()
	return int(value) if value.isdecimal() else None


def set_channel(by: discord.Member, channel: discord.TextChannel | None) -> None :
	"""Picks where announcements go in this server; None: it gets none. Raises Refused."""
	if not StaffScopes.has_scope(by, StaffScopes.ANNOUNCE) :
		raise Refused("You can't change where announcements go.")
	guild, key = by.guild, ConfigMapping.NETWORK_ANNOUNCE_CHANNEL
	if channel is None :
		ConfigData().remove_key(guild.id, key)
	else :
		need(channel, PERMISSIONS, "post announcements")
		ConfigData().add_key(guild.id, key, channel.id, overwrite=True)
	log_change_by(guild, by, key, channel.mention if channel else None)


def place(guild: discord.Guild, embed: bool = False) -> discord.TextChannel :
	"""Where an announcement goes in this server. Raises Refused if it can't. The text has no mention of the channel: it's
	read in another server."""
	chosen = channel_id(guild.id)
	if chosen is None :
		raise Refused(NO_CHANNEL)
	channel = guild.get_channel(chosen)
	if not isinstance(channel, discord.TextChannel) :
		raise Refused("The announcement channel no longer exists. Pick another one with `/network channel` in that server.")
	if missing := check_missing_channel_permissions(channel, PERMISSIONS + ["embed_links"] * embed) :
		raise Refused(f"I miss permissions in #{safe_name(channel.name)}: {', '.join(map(humanize_permission, missing))}.")
	return channel


# == Writing one ==

@dataclass(frozen=True)
class Wording :
	"""What to post: a text, an embed, or both. `embed` is the saved embed's content, `name` its name."""
	text: str = ""
	name: str = ""
	embed: dict | None = None


def sender_network(by: discord.Member) -> ServerNetworks :
	"""The network that `by` may post announcements in. Raises Refused."""
	network = Networks.network_of(by.guild)
	if network is None :
		raise Refused(Networks.NO_NETWORK)
	if network.home_server_id != by.guild.id :
		raise Refused("Announcements are posted from the network's home server. Use this command there.")
	if not StaffScopes.has_scope(by, StaffScopes.ANNOUNCE) :
		raise Refused("You can't post announcements in this network.")
	return network


class Announcement :
	"""One announcement, from the first words to the report."""

	def __init__(self, bot, network: ServerNetworks) :
		self.bot, self.network_id, self.home_id = bot, network.id, network.home_server_id
		self.shared = Wording()
		self.own: dict[int, Wording] = {}
		# Server -> why it can't be posted there, or None. As the sender saw it.
		self.servers: dict[int, str | None] = {}
		self.posted = False

	@property
	def ready(self) -> list[int] :
		return [server_id for server_id, why in self.servers.items() if why is None]

	def wording(self, server_id: int) -> Wording :
		return self.own.get(server_id, self.shared)

	def write(self, by: discord.Member, text: str, embed: str, server_id: int | None = None) -> None :
		"""Sets the words for one server, or without `server_id` for every server without its own. Raises Refused."""
		self._still_open(by)
		text, embed, data = text.strip(), embed.strip(), None
		if embed :
			row = Embeds.by_name(self.home_id, embed)
			if row is None :
				raise Refused("There is no saved embed with that name in this server. `/embed list` shows them.")
			data = dict(row.data)
		if not text and data is None :
			raise Refused("Write a text, or fill in the name of a saved embed.")
		wording = Wording(text, embed, data)
		if server_id is None :
			self.shared = wording
		else :
			self.own[server_id] = wording

	async def look(self) -> None :
		"""Finds out where it can be posted. Raises Paused if the network doesn't work now."""
		network = await self._network()
		found = {}
		for server_id in NetworkTransactions().member_ids(self.network_id) :
			try :
				place(await Networks.server_of(self.bot, network, server_id), self.wording(server_id).embed is not None)
				found[server_id] = None
			except Refused as why :
				found[server_id] = str(why)
		self.servers = found

	def filled(self, guild: discord.Guild) -> dict :
		"""The message for this server, as arguments for send()."""
		wording = self.wording(guild.id)
		context = {"server" : escape_mentions(guild.name), "member_count" : guild.member_count or 0}
		message = {"content" : fit(render(wording.text, context)) or None, "allowed_mentions" : discord.AllowedMentions.none()}
		if wording.embed is not None :
			message["embed"] = Embeds.build(wording.embed, context)
		return message

	def _still_open(self, by: discord.Member) -> None :
		if sender_network(by).id != self.network_id :
			raise Refused("The network no longer exists.")
		if self.posted :
			raise Refused("This announcement was posted already.")

	async def _network(self) -> ServerNetworks :
		network = NetworkTransactions().get(self.network_id)
		if network is None :
			raise Paused("The network no longer exists.")
		await Networks.home_of(self.bot, network)
		return network

	# == Posting ==

	async def post(self, by: discord.Member, tell: Tell) -> None :
		"""Posts it in every server that was ready when the sender last looked. `tell` gets the report, as lines."""
		self._still_open(by)
		if not self.ready :
			raise Refused("There is no server where I can post it.")
		self.posted = True  # before the first await: a second click must not post it twice
		try :
			await self._network()
		except Refused :
			self.posted = False
			raise
		for server_id in self.ready :
			self.servers[server_id] = UNSURE
			Queue().add(self._post_in(server_id), priority=0)
		Queue().add(self._report(by, tell), priority=0)

	async def _post_in(self, server_id: int) -> None :
		try :
			guild = await Networks.server_of(self.bot, await self._network(), server_id)
			await place(guild, self.wording(server_id).embed is not None).send(**self.filled(guild))
			self.servers[server_id] = None
		except Refused as why :
			self.servers[server_id] = str(why)
		except discord.Forbidden :
			self.servers[server_id] = "Discord didn't let me post there."
		except Exception as e :  # it may be posted anyway, so the report stays unsure. The error can quote the text.
			logging.error(f"An announcement in {server_id} failed: {type(e).__name__}")

	async def _report(self, by: discord.Member, tell: Tell) -> None :
		lines, untold = self.lines(), []
		try :
			await tell([f"Posted in {len(self.ready)} of {len(self.servers)} servers.", *lines])
		except discord.HTTPException as e :
			# After 15 minutes Discord no longer lets the bot answer. Then the log gets the whole list.
			logging.info(f"Couldn't show the report of an announcement: {e.status}")
			untold = lines
		LogRouter.post(by.guild, LogCategory.BOT_SETTINGS, announced(by, len(self.ready), len(self.servers), untold))

	def lines(self) -> list[str] :
		"""Each server and why it can't be posted there, or wasn't."""
		return [f"- {'✅' if why is None else '⚠️'} {Networks.name_of(self.bot, server_id)}{f': {why}' if why else ''}"
		        for server_id, why in self.servers.items()]
