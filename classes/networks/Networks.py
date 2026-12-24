"""Server networks (section 18, runbook item 18-1): the servers of one owner, linked to share roles and announcements.

The rules are the same as those of Banwatch's ban networks, but both bots keep their own networks:

- **Same owner, always.** Only the owner of a server links it, and only to servers they own. That is checked again
  before every sync and every announcement, with an answer from Discord that is at most FRESH seconds old. A server that
  got another owner is taken out of the network. If the home server got another owner, everything stops.
- **One network per server**, with up to 25 servers. The home server is the one that made the network.
- **Premium** of the home server covers the whole network. While it has none, everything stops but nothing is deleted.
  The same goes for a server where the Networks module is off, and for all of them if it's off in the home server.
- When the bot leaves a server, its place in the network goes with the rest of its data after 30 days. Is that the home
  server, then the network goes.

create() to delete() are the one write path, for /network and the dashboard. They take the member who asks (`by`),
refuse with a text for that member, and log the change in the servers that are involved. Nobody is ever told about a
server they don't own: a server that isn't theirs and one that doesn't exist get the same answer.

Anything that works in the network asks home_of() and server_of() first, right before it acts:

	home = await home_of(bot, network)
	guild = await server_of(bot, network, server_id)        # both raise Paused, which says why not
"""
import logging
import time

import discord

from classes.automation.common import Refused, log_change_by
from classes.kernel import Modules
from classes.kernel.AccessControl import AccessControl
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Roles import safe_name
from database.database import ServerNetworks
from database.transactions.NetworkTransactions import MAX_MEMBERS, NetworkError, NetworkTransactions
from project.data import BOT_NAME

MAX_NAME = 100
# How long an answer from Discord about who owns a server is good for, in seconds. A big sync asks once a minute.
FRESH = 60
NOT_OWNER = "Only the server owner can manage server networks."
NO_NETWORK = "This server isn't in a network. Start one with `/network create`."
NOT_YOURS = (f"I couldn't find that server among the servers you own that {BOT_NAME} is in. A network only links servers "
             f"with the same owner.")

# server -> when Discord said who owns it (monotonic), and who
_owners: dict[int, tuple[float, int]] = {}


class Paused(Refused) :
	"""The network, or one server in it, can't be used now. Nothing is deleted. The text says why."""


def reset() -> None :
	"""Forgets who owns what. For tests."""
	_owners.clear()


# == Who owns it ==

async def owner_of(bot, guild: discord.Guild) -> int :
	"""Who owns the server according to Discord itself. Raises Paused if Discord doesn't say."""
	known, now = _owners.get(guild.id), time.monotonic()
	# guild.owner_id is what Discord told us last: when that differs, somebody changed it just now.
	if known is None or now - known[0] > FRESH or known[1] != guild.owner_id :
		try :
			owner_id = (await bot.fetch_guild(guild.id, with_counts=False)).owner_id
		except discord.HTTPException as e :
			logging.warning(f"Networks: Discord didn't say who owns {guild.id}: {e}")
			owner_id = None
		if owner_id is None :
			raise Paused("Discord didn't tell me who owns the server. Try again later.")
		known = _owners[guild.id] = (now, owner_id)
	return known[1]


# == May the network be used now? ==

def _here(bot, server_id: int) -> discord.Guild :
	guild = bot.get_guild(server_id)
	if guild is None :
		raise Paused(f"{BOT_NAME} isn't in this server.")
	if guild.unavailable :
		raise Paused("Discord has a problem with this server right now.")
	if not Modules.is_enabled(server_id, Modules.NETWORKS) :
		raise Paused("The Networks module is off. Switch it on with `/modules switch`.")
	return guild


async def home_of(bot, network: ServerNetworks) -> discord.Guild :
	"""The network's home server, if the network may work now. Raises Paused."""
	if not AccessControl().is_premium(network.home_server_id) :
		raise Paused("The home server has no premium.")
	try :
		guild = _here(bot, network.home_server_id)
	except Paused as why :
		raise Paused(f"Home server: {why}") from None
	if await owner_of(bot, guild) != network.owner_id :
		raise Paused("The home server has another owner now. They can delete this network with `/network delete`.")
	return guild


async def server_of(bot, network: ServerNetworks, server_id: int) -> discord.Guild :
	"""A server in the network, if the network may do something there now. Raises Paused. A server that got another
	owner is taken out of the network. Ask home_of() too: this says nothing about the network itself."""
	if server_id not in NetworkTransactions().member_ids(network.id) :
		raise Paused("This server is no longer in the network.")
	guild = _here(bot, server_id)
	if await owner_of(bot, guild) == network.owner_id :
		return guild
	if server_id != network.home_server_id :
		_take_out(bot, network, guild)
	raise Paused("This server has another owner now, so it was taken out of the network.")


def _take_out(bot, network: ServerNetworks, guild: discord.Guild) -> None :
	if not NetworkTransactions().remove_member(network.id, guild.id) :
		return
	logging.info(f"Networks: {guild.id} has another owner and was taken out of network {network.id}")
	LogRouter.post(guild, LogCategory.BOT_SETTINGS, entries.left_network(None))
	if home := bot.get_guild(network.home_server_id) :
		LogRouter.post(home, LogCategory.BOT_SETTINGS, entries.left_network(guild.name))


# == Reading ==

def network_of(guild: discord.Guild) -> ServerNetworks | None :
	"""The server's network, for whoever is looking from that server. None if it's a network of a former owner, unless this
	is its home server: then the new owner has to be able to delete it."""
	network = NetworkTransactions().for_server(guild.id)
	if network is None or guild.owner_id != network.owner_id and network.home_server_id != guild.id :
		return None
	return network


def may_see_servers(member: discord.Member, network: ServerNetworks) -> bool :
	"""Whether this member may see which servers are in the network: its owner, and staff of the home server."""
	guild = member.guild
	return member.id == network.owner_id or guild.id == network.home_server_id and guild.owner_id == network.owner_id


def name_of(bot, server_id: int) -> str :
	guild = bot.get_guild(server_id)
	return safe_name(guild.name) if guild else f"a server I'm not in (`{server_id}`)"


async def state_of(bot, network: ServerNetworks, server_id: int) -> str | None :
	"""Why the network does nothing in this server, or None."""
	try :
		await server_of(bot, network, server_id)
	except Paused as why :
		return str(why)
	return None


# == Changing ==

def _owner_only(by: discord.Member) -> None :
	if by.id != by.guild.owner_id :
		raise Refused(NOT_OWNER)


def own_network(by: discord.Member) -> ServerNetworks :
	"""The network of the server `by` is in, if they own both. For every change, except deleting."""
	_owner_only(by)
	network = network_of(by.guild)
	if network is None :
		raise Refused(NO_NETWORK)
	if network.owner_id != by.id :
		raise Refused("This network was made by the former owner of this server. Delete it with `/network delete`, then "
		              "you can make your own.")
	return network


async def _owned_guild(bot, by: discord.Member, server_id: int) -> discord.Guild :
	guild = bot.get_guild(server_id)
	if guild is None or guild.owner_id != by.id :
		raise Refused(NOT_YOURS)
	if await owner_of(bot, guild) != by.id :
		raise Refused(NOT_YOURS)
	return guild


def _forget_former_owner(guild: discord.Guild, owner_id: int) -> None :
	"""Takes the server out of a network of somebody who owned it before."""
	network = NetworkTransactions().for_server(guild.id)
	if network is not None and network.owner_id != owner_id and network.home_server_id != guild.id :
		NetworkTransactions().remove_member(network.id, guild.id)


def checked(change, *arguments) :
	"""Runs a change, with its refusal as the one that commands and the dashboard know."""
	try :
		return change(*arguments)
	except NetworkError as why :
		raise Refused(str(why)) from None


def clean_name(name: str) -> str :
	name = " ".join(name.split())
	if not name or len(name) > MAX_NAME :
		raise Refused(f"The name of a network must have 1 to {MAX_NAME} characters.")
	return name


async def create(bot, by: discord.Member, name: str) -> ServerNetworks :
	"""Makes a network with this server as its home."""
	_owner_only(by)
	name = clean_name(name)
	if not AccessControl().is_premium(by.guild.id) :
		raise Refused("This server needs premium to be the home of a network. It then covers the other servers too.")
	await _owned_guild(bot, by, by.guild.id)
	_forget_former_owner(by.guild, by.id)
	network = checked(NetworkTransactions().create, name, by.id, by.guild.id, by.id)
	log_change_by(by.guild, by, "server network", f"made {safe_name(name)}, with this server as its home")
	return network


async def add(bot, by: discord.Member, server_id: int) -> discord.Guild :
	"""Adds another server of this owner to the network."""
	network = own_network(by)
	if not AccessControl().is_premium(network.home_server_id) :
		raise Refused("The home server of this network needs premium to add servers.")
	guild = await _owned_guild(bot, by, server_id)
	_forget_former_owner(guild, by.id)
	checked(NetworkTransactions().add_member, network.id, guild.id, by.id)
	log_change_by(guild, by, "server network", f"joined {safe_name(network.name)}")
	log_change_by(by.guild, by, "server network", f"added {safe_name(guild.name)}")
	return guild


def remove(bot, by: discord.Member, server_id: int) -> str :
	"""Takes a server out of the network, or this one (leaving). Returns its name."""
	network = own_network(by)
	if not checked(NetworkTransactions().remove_member, network.id, server_id) :
		raise Refused("That server isn't in this network.")
	guild, name = bot.get_guild(server_id), name_of(bot, server_id)
	if guild is not None :
		log_change_by(guild, by, "server network", f"left {safe_name(network.name)}")
	if server_id != by.guild.id :
		log_change_by(by.guild, by, "server network", f"removed {name}")
	return name


def deletable(by: discord.Member) -> ServerNetworks :
	"""The network that `by` can delete here. Only the owner of its home server can, also when they didn't make it."""
	_owner_only(by)
	network = NetworkTransactions().for_server(by.guild.id)
	if network is None or network.home_server_id != by.guild.id :
		raise Refused("This server isn't the home of a network. To take it out of one, use `/network leave`.")
	return network


def delete(bot, by: discord.Member) -> str :
	"""Deletes the network. Returns its name."""
	network = deletable(by)
	server_ids = NetworkTransactions().member_ids(network.id)
	NetworkTransactions().delete(network.id)
	for server_id in server_ids :
		guild = bot.get_guild(server_id)
		if guild is not None and guild.owner_id == network.owner_id or server_id == by.guild.id :
			log_change_by(guild or by.guild, by, "server network", f"deleted {safe_name(network.name)}")
	return network.name
