"""Invites to other Discord servers. The server's own invites are always fine, and so are the servers staff list.

An invite only says which server it is for when Discord is asked. That happens only for messages with an invite, and
the answers are kept for a while. An invite Discord doesn't know (any more) counts as one to another server; when
Discord can't be asked, the message stays.
"""
import asyncio
import re
from time import monotonic
from urllib.parse import unquote

import discord

from classes.automation.common import Refused
from classes.automod.rules import Hit, Lines, Rule, rule_type

_INVITE = re.compile(r"(?:discord(?:app)?\.com[/\\]+invite|discord\.gg|(?<!\w)\.gg)[/\\]+(?:invite[/\\]+)?([\w-]{2,100})",
                     re.IGNORECASE)
_SERVER_ID = re.compile(r"\d{17,20}")
KEEP = 600
MAX_KEPT = 2000
# A message with more different invites than this is advertising, whatever they are for.
MAX_LOOKUPS = 5
TIMEOUT = 5

# Asks Discord about invites; listeners/AutoModListener.py sets it.
bot: discord.Client | None = None
_known: dict[str, tuple[int | None, float]] = {}


def codes(text: str) -> list[str] :
	"""The different invite codes in a cleaned text."""
	return list(dict.fromkeys(_INVITE.findall(unquote(text) if "%" in text else text)))


def _listed(line: str) -> str :
	if _SERVER_ID.fullmatch(line) :
		return line
	found = codes(line)
	if not found :
		raise Refused(f"`{line[:80].replace('`', '')}` isn't a server ID or an invite link.")
	return f"discord.gg/{found[0]}"


async def server_of(code: str) -> int | None :
	"""The ID of the server an invite is for, or None if there is none. Raises when Discord can't be asked."""
	if code in _known and _known[code][1] > monotonic() :
		return _known[code][0]
	try :
		invite = await asyncio.wait_for(bot.fetch_invite(code, with_counts=False, with_expiration=False), TIMEOUT)
		server = invite.guild.id if invite.guild else None
	except discord.NotFound :
		server = None
	if len(_known) >= MAX_KEPT :
		_known.clear()
	_known[code] = (server, monotonic() + KEEP)
	return server


@rule_type
class Invites(Rule) :
	"""Invites to other servers."""
	kind = "invites"
	label = "Invites"
	help = "Messages with an invite to another Discord server."
	says = "Posted an invite to another server"
	refusal = "It has an invite to another server in it."
	checks_text = True
	fields = (Lines("servers", "Servers you allow", "One server ID or invite link per line. Your own server is always allowed.",
	                clean=_listed),)

	def __init__(self, settings: dict) :
		super().__init__(settings)
		listed = self.settings["servers"]
		self.servers = {int(line) for line in listed if line.isdecimal()}
		self.codes = {line.rpartition("/")[2] for line in listed if not line.isdecimal()}

	def _unknown(self, seen) -> list[str] :
		own = getattr(seen.guild, "vanity_url_code", None)
		return [code for code in codes(seen.clean) if code not in self.codes and code != own]

	def check(self, seen) -> Hit | None :
		return Hit() if self._unknown(seen) else None

	async def confirm(self, seen, hit) -> Hit | None :
		unknown = self._unknown(seen)
		if len(unknown) > MAX_LOOKUPS :
			return hit
		if bot is None :
			return None
		for code in unknown :
			try :
				server = await server_of(code)
			except (discord.HTTPException, asyncio.TimeoutError, OSError) :
				continue
			if server != seen.guild.id and server not in self.servers :
				return Hit(f"server {server}" if server else "an invite that doesn't work")
		return None
