"""Server networks for the dashboard (runbook items 18-1 to 18-3): what `/network` sets up, through classes/networks.

Linking and role pairs are for the owner only. The answers name the other servers only to the owner and to staff of the
home server. There is no route that posts an announcement.
"""
from typing import Annotated

import discord
from fastapi import Request
from pydantic import Field

from api.helpers.setup import Body, Id, MAX_ID, asks, channel_of, not_found, readable, role_of, setup_router, text_id
from classes.automation.common import Refused
from classes.kernel.Modules import NETWORKS
from classes.kernel.StaffScopes import ANNOUNCE
from classes.networks import Announcements, Networks, RoleSync
from database.transactions.NetworkTransactions import MAX_MEMBERS, NetworkTransactions
from database.transactions.RoleSyncTransactions import MAX_PAIRS, RoleSyncTransactions

router = setup_router()


class NewNetwork(Body) :
	"""A new network, with this server as its home."""
	name: Annotated[str, Field(min_length=1, max_length=Networks.MAX_NAME)]


class NewServer(Body) :
	"""Another server of the same owner."""
	server_id: Id


class NewPair(Body) :
	"""A role in this home server, and the role it gives in another server of the network."""
	home_role_id: Id
	server_id: Id
	role_id: Id


class Verified(Body) :
	"""The role that members need before they get synced roles; null: none."""
	role_id: Id | None


class Channel(Body) :
	"""Where this server gets announcements; null: it gets none."""
	channel_id: Id | None


def channel_data(guild: discord.Guild) -> dict :
	chosen, why = Announcements.channel_id(guild.id), None
	if chosen is not None :
		try :
			Announcements.place(guild)
		except Refused as refused :
			why = str(refused)
	return {"channel_id" : text_id(chosen), "problem" : why}


def pairs_data(bot, home: discord.Guild, network_id: int) -> list[dict] :
	"""`extra` counts members who have the role there without a role here that gives it."""
	pairs, found = RoleSyncTransactions().for_network(network_id), []
	for pair in pairs :
		guild = bot.get_guild(pair.target_server_id)
		role, why = guild and guild.get_role(pair.target_role_id), RoleSync.pair_problem(home, guild, pair)
		found.append({"id" : str(pair.id), "home_role_id" : str(pair.home_role_id), "server_id" : str(pair.target_server_id),
		              "role_id" : str(pair.target_role_id), "role_name" : role.name if role else None,
		              "problem" : why and readable(guild, why),
		              "extra" : RoleSync.without_home_role(home, guild, pair, pairs) if guild else 0})
	return found


async def as_data(bot, by: discord.Member) -> dict :
	"""The network as this member may see it."""
	network, guild = Networks.network_of(by.guild), by.guild
	here = {"verified" : {"role_id" : text_id(RoleSync.verified_id(guild.id)),
	                      "problem" : (why := RoleSync.verified_problem(guild)) and readable(guild, why)},
	        "announcements" : channel_data(guild)}
	if network is None :
		return here | {"network" : None}
	paused = None
	try :
		await Networks.home_of(bot, network)
	except Networks.Paused as why :
		paused = readable(by.guild, str(why))
	server_ids = NetworkTransactions().member_ids(network.id)
	shown = server_ids if Networks.may_see_servers(by, network) else [by.guild.id]
	servers = []
	for server_id in shown :
		guild, why = bot.get_guild(server_id), await Networks.state_of(bot, network, server_id)
		servers.append({"server_id" : str(server_id), "name" : guild.name if guild else None,
		                "is_home"   : server_id == network.home_server_id, "problem" : why and readable(by.guild, why)})
	is_home = network.home_server_id == by.guild.id
	return here | {"network" : {
		"name"    : network.name, "is_home" : is_home, "paused" : paused, "servers" : servers, "server_count" : len(server_ids),
		"pairs"   : pairs_data(bot, by.guild, network.id) if is_home and Networks.may_see_servers(by, network) else []}}


@router.get("/networks/{guildid}")
async def get_network(request: Request, guildid: int, by: discord.Member = asks(NETWORKS, scope=ANNOUNCE)) :
	"""The server's network, and what is wrong with it."""
	return await as_data(request.app.state.bot, by) | {"limits" : {"servers" : MAX_MEMBERS, "name" : Networks.MAX_NAME,
	                                                               "pairs" : MAX_PAIRS}}


@router.post("/networks/{guildid}", status_code=201)
async def create_network(request: Request, guildid: int, new: NewNetwork, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Starts a network with this server as its home."""
	await Networks.create(request.app.state.bot, by, new.name)
	return await as_data(request.app.state.bot, by)


@router.delete("/networks/{guildid}")
async def delete_network(request: Request, guildid: int, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Deletes the network that this server is the home of."""
	name = Networks.delete(request.app.state.bot, by)
	return {"message" : f"Network {name} deleted"}


@router.post("/networks/{guildid}/servers", status_code=201)
async def add_server(request: Request, guildid: int, new: NewServer, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Adds another server of this owner. One that isn't theirs and one that doesn't exist get the same answer."""
	await Networks.add(request.app.state.bot, by, new.server_id)
	return await as_data(request.app.state.bot, by)


@router.delete("/networks/{guildid}/servers/{serverid}")
async def remove_server(request: Request, guildid: int, serverid: int, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Takes a server out of the network; this server itself leaves."""
	network = Networks.own_network(by)
	if serverid > MAX_ID or serverid not in NetworkTransactions().member_ids(network.id) :
		raise not_found("Server")
	Networks.remove(request.app.state.bot, by, serverid)
	return await as_data(request.app.state.bot, by)


@router.put("/networks/{guildid}/verified")
async def set_verified_role(request: Request, guildid: int, change: Verified, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Picks the role that members need in this server before they get synced roles."""
	RoleSync.set_verified(by, role_of(by.guild, change.role_id))
	return await as_data(request.app.state.bot, by)


@router.put("/networks/{guildid}/channel")
async def set_announcement_channel(request: Request, guildid: int, change: Channel,
                                   by: discord.Member = asks(NETWORKS, scope=ANNOUNCE)) :
	"""Picks where this server gets announcements. Posting one is only possible on Discord, after a preview."""
	Announcements.set_channel(by, channel_of(by.guild, change.channel_id))
	return await as_data(request.app.state.bot, by)


@router.post("/networks/{guildid}/pairs", status_code=201)
async def add_pair(request: Request, guildid: int, new: NewPair, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Makes a role pair, in the home server. Who should have the role already gets it in the background."""
	bot, home_role = request.app.state.bot, role_of(by.guild, new.home_role_id)
	pair = await RoleSync.add_pair(bot, by, home_role, new.server_id, new.role_id)
	job = await RoleSync.sync_now(bot, pair.network_id, pair.target_server_id)
	return await as_data(bot, by) | {"id" : str(pair.id), "members" : job.total}


@router.delete("/networks/{guildid}/pairs/{pairid}")
async def remove_pair(request: Request, guildid: int, pairid: int, by: discord.Member = asks(NETWORKS, owner=True)) :
	"""Removes a role pair. Members keep their roles."""
	if pairid not in {pair.id for pair in RoleSync.pairs_of(by)} :
		raise not_found("Role pair")
	RoleSync.remove_pair(request.app.state.bot, by, pairid)
	return await as_data(request.app.state.bot, by)
