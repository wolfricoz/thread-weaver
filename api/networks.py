"""Server networks for the dashboard (runbook items 18-1 to 18-3): what `/network` sets up, through classes/networks.

Linking and role pairs are for the owner only. The answers name the other servers only to the owner and to staff of the
home server. There is no route that posts an announcement.
"""
from typing import Annotated

import discord
from fastapi import Request
from pydantic import Field

from api.helpers.setup import Body, Id, MAX_ID, asks, not_found, readable, setup_router
from classes.kernel.Modules import NETWORKS
from classes.kernel.StaffScopes import ANNOUNCE
from classes.networks import Networks
from database.transactions.NetworkTransactions import MAX_MEMBERS, NetworkTransactions

router = setup_router()


class NewNetwork(Body) :
	"""A new network, with this server as its home."""
	name: Annotated[str, Field(min_length=1, max_length=Networks.MAX_NAME)]


class NewServer(Body) :
	"""Another server of the same owner."""
	server_id: Id


async def as_data(bot, by: discord.Member) -> dict :
	"""The network as this member may see it."""
	network = Networks.network_of(by.guild)
	if network is None :
		return {"network" : None}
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
	return {"network" : {"name"    : network.name, "is_home" : network.home_server_id == by.guild.id, "paused" : paused,
	                     "servers" : servers, "server_count" : len(server_ids)}}


@router.get("/networks/{guildid}")
async def get_network(request: Request, guildid: int, by: discord.Member = asks(NETWORKS, scope=ANNOUNCE)) :
	"""The server's network, and what is wrong with it."""
	return await as_data(request.app.state.bot, by) | {"limits" : {"servers" : MAX_MEMBERS, "name" : Networks.MAX_NAME}}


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
