"""/network: servers of one owner, linked (premium). See classes/networks/Networks.py for the rules."""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog

from classes.automation.common import Refused
from classes.kernel import Modules, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Modules import NETWORKS, ModuleCog
from classes.networks import Networks
from classes.permissions.Roles import safe_name
from classes.roles.RolePicks import say
from classes.support.Refusals import tell
from classes.templating import fit
from database.database import ServerNetworks
from database.transactions.NetworkTransactions import MAX_MEMBERS, NetworkTransactions
from views.buttons.ConfirmButtons import ConfirmButtons

EMBED_LIMIT = 4096
STAYS = "Roles that members already have stay."


def _choices(names: dict[int, str], current: str) -> list[Choice[str]] :
	typed = current.lower()
	return [Choice(name=name[:100], value=str(number)) for number, name in names.items() if typed in name.lower()][:25]


def _id(server: str) -> int :
	"""The server picked in a command; 0, which is no server, for anything that isn't an ID."""
	return int(server) if server.isdecimal() and len(server) < 20 and int(server) < 2 ** 63 else 0


async def _servers_to_add(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""The servers the owner can still add: theirs, with the bot in it, and not in this network."""
	if interaction.user.id != interaction.guild.owner_id :
		return []
	network = Networks.network_of(interaction.guild)
	taken = set(NetworkTransactions().member_ids(network.id)) if network else set()
	return _choices({guild.id : guild.name for guild in interaction.client.guilds
	                 if guild.owner_id == interaction.user.id and guild.id not in taken | {interaction.guild.id}}, current)


async def _linked_servers(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""The other servers in the network, for its owner. Without the home server, which can't be taken out."""
	network = Networks.network_of(interaction.guild)
	if network is None or interaction.user.id != network.owner_id :
		return []
	names = {}
	for server_id in NetworkTransactions().member_ids(network.id) :
		if server_id not in (interaction.guild.id, network.home_server_id) :
			guild = interaction.client.get_guild(server_id)
			names[server_id] = guild.name if guild else f"Unknown server {server_id}"
	return _choices(names, current)


@app_commands.guild_only()
class NetworkCommands(ModuleCog, GroupCog, name="network", description="Link the servers you own (premium)") :
	"""Link the servers you own, to share roles and announcements (premium)."""
	module = NETWORKS

	def __init__(self, bot: Bot) :
		self.bot = bot

	# == Linking ==

	@app_commands.command(name="create", description="[PREMIUM] Start a network with this server as its home")
	@app_commands.describe(name="What to call it; only you and your staff see this")
	@AccessControl().check_premium()
	async def create(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, Networks.MAX_NAME]) :
		"""
		Starts a network with this server as its home. Add your other servers with `/network add`, up to 25 in total. All servers in a network have the same owner, and a server can be in one network.

		The home server's premium covers the whole network. When it ends, the network pauses until you renew it; nothing is deleted. The Networks module must be on in every server that takes part.

		This is not the same as a ban network in Banwatch: you set that up there.

		**Permissions:**
		- Server owner
		- Premium
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			network = await Networks.create(interaction.client, interaction.user, name)
		except Refused as refused :
			await tell(interaction, refused)
			return
		await say(interaction, f"Made the network **{safe_name(network.name)}** with this server as its home. Add your other "
		                       f"servers with `/network add`, up to {MAX_MEMBERS} in total.")

	@app_commands.command(name="add", description="[PREMIUM] Add another server you own to this server's network")
	@app_commands.describe(server="One of your servers that I'm in")
	@app_commands.autocomplete(server=_servers_to_add)
	async def add(self, interaction: discord.Interaction, server: str) :
		"""
		Adds another server to the network this server is in. You must own both servers, and the bot must be in both. If a server gets another owner later, the bot takes it out of the network.

		Switch the Networks module on in the other server too, with `/modules switch` there.

		**Permissions:**
		- Owner of both servers
		- Premium in the network's home server
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			guild = await Networks.add(interaction.client, interaction.user, _id(server))
		except Refused as refused :
			await tell(interaction, refused)
			return
		lines = [f"Added **{safe_name(guild.name)}** to the network."]
		if not Modules.is_enabled(guild.id, NETWORKS) :
			lines.append("⚠️ The Networks module is off there, so nothing happens in it yet. Switch it on with "
			             "`/modules switch` in that server.")
		await say(interaction, "\n".join(lines))

	@app_commands.command(name="remove", description="Take another server out of this server's network")
	@app_commands.describe(server="The server to take out")
	@app_commands.autocomplete(server=_linked_servers)
	async def remove(self, interaction: discord.Interaction, server: str) :
		"""
		Takes another server out of the network this server is in. Roles that members already have stay. To take this server out, use `/network leave`.

		**Permissions:**
		- Server owner
		"""
		await self._remove(interaction, _id(server))

	@app_commands.command(name="leave", description="Take this server out of its network")
	async def leave(self, interaction: discord.Interaction) :
		"""
		Takes this server out of its network. Roles that members already have stay. The home server can't leave: use `/network delete` there.

		**Permissions:**
		- Server owner
		"""
		await self._remove(interaction, interaction.guild.id)

	@staticmethod
	async def _remove(interaction: discord.Interaction, server_id: int) -> None :
		try :
			name = Networks.remove(interaction.client, interaction.user, server_id)
		except Refused as refused :
			await tell(interaction, refused)
			return
		who = "This server" if server_id == interaction.guild.id else f"**{name}**"
		await say(interaction, f"{who} is no longer in the network. {STAYS}")

	@app_commands.command(name="delete", description="Delete the network that this server is the home of")
	async def delete(self, interaction: discord.Interaction) :
		"""
		Deletes the network that this server is the home of, after asking you to confirm. Every server leaves it. Roles that members already have stay.

		**Permissions:**
		- Server owner, in the home server
		"""
		try :
			name = safe_name(Networks.deletable(interaction.user).name)
			if not await ConfirmButtons().send_confirmation(
					interaction, f"Delete the network **{name}**? Every server leaves it. {STAYS}", "Deleting it…") :
				return
			# Asks again who owns the server: a while can have passed.
			Networks.delete(interaction.client, interaction.user)
		except Refused as refused :
			await tell(interaction, refused)
			return
		await say(interaction, f"Deleted the network **{name}**.")

	@app_commands.command(name="info", description="Show this server's network and what is wrong with it")
	@StaffScopes.require_scope(StaffScopes.ANNOUNCE)
	async def info(self, interaction: discord.Interaction) :
		"""
		Shows the network this server is in, and whether it works: the home server's premium, and per server whether the bot can do its work there. Only the owner, and staff in the home server, see which servers are in it.

		**Permissions:**
		- Administrator, or a staff group that can post network announcements
		"""
		network = Networks.network_of(interaction.guild)
		if network is None :
			await say(interaction, Networks.NO_NETWORK)
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		embed = await self.info_embed(interaction.client, interaction.user, network)
		await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

	@staticmethod
	async def info_embed(bot, member: discord.Member, network: ServerNetworks) -> discord.Embed :
		"""[skip]"""
		paused = None
		try :
			await Networks.home_of(bot, network)
		except Networks.Paused as why :
			paused = str(why)
		lines = [f"⏸️ Paused. {paused}" if paused else "The network works."]
		server_ids = NetworkTransactions().member_ids(network.id)
		if Networks.may_see_servers(member, network) :
			lines.append(f"\n**Servers ({len(server_ids)} of {MAX_MEMBERS})**")
			for server_id in server_ids :
				home = " (home)" if server_id == network.home_server_id else ""
				why = await Networks.state_of(bot, network, server_id)
				lines.append(f"- {Networks.name_of(bot, server_id)}{home}{f': ⚠️ {why}' if why else ''}")
		else :
			why = await Networks.state_of(bot, network, member.guild.id)
			lines.append(f"⚠️ Here: {why}" if why else f"This server is one of {len(server_ids)}.")
		return discord.Embed(title=f"Network: {safe_name(network.name)}"[:256], description=fit("\n".join(lines), EMBED_LIMIT),
		                     colour=discord.Colour.orange() if paused else discord.Colour.green())


async def setup(bot: Bot) :
	await bot.add_cog(NetworkCommands(bot))
