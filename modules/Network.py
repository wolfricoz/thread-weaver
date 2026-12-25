"""/network: servers of one owner, linked (premium). See classes/networks/Networks.py for the rules."""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog

from classes.automation.common import Refused, pages
from classes.kernel import Modules, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Modules import NETWORKS, ModuleCog
from classes.networks import Announcements, Networks, RoleSync
from classes.permissions.Roles import cannot_give, safe_name
from classes.roles.RolePicks import say
from classes.support.Refusals import tell
from classes.templating import fit
from database.database import RoleSyncPairs, ServerNetworks
from database.transactions.NetworkTransactions import MAX_MEMBERS, NetworkTransactions
from views.buttons.ConfirmButtons import ConfirmButtons
from views.networks.AnnounceLayout import ask_first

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


async def _roles_there(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""The roles of the server picked in the option before it, if it's the owner's."""
	guild = interaction.client.get_guild(_id(str(getattr(interaction.namespace, "server", None) or "")))
	if guild is None or not interaction.user.id == guild.owner_id == interaction.guild.owner_id :
		return []
	return _choices({role.id : role.name for role in sorted(guild.roles, reverse=True) if cannot_give(role) is None}, current)


def _role_name(guild: discord.Guild | None, role_id: int) -> str :
	role = guild and guild.get_role(role_id)
	return role.name if role else f"deleted role {role_id}"


async def _pairs(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""The network's role pairs, for its owner."""
	try :
		pairs = RoleSync.pairs_of(interaction.user)
	except Refused :
		return []
	names = {}
	for pair in pairs :
		guild = interaction.client.get_guild(pair.target_server_id)
		names[pair.id] = (f"{_role_name(interaction.guild, pair.home_role_id)} → {_role_name(guild, pair.target_role_id)} in "
		                  f"{guild.name if guild else pair.target_server_id}")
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

	# == Role sync ==

	rolesync = app_commands.Group(name="rolesync", description="Roles here that give a role in your other servers")

	@rolesync.command(name="add", description="[PREMIUM] Let a role here give a role in another server of the network")
	@app_commands.rename(home_role="role", target_role="gives")
	@app_commands.describe(home_role="Members who have this role here…", server="…and are in this server…",
	                       target_role="…get this role there")
	@app_commands.autocomplete(server=_linked_servers, target_role=_roles_there)
	async def rolesync_add(self, interaction: discord.Interaction, home_role: discord.Role, server: str, target_role: str) :
		"""
		Makes a role pair, in the home server: members with the first role here get the second role in the other server, and lose it there when they lose the role here or leave this server. It goes one way: changes in the other server do nothing here. Two roles can give the same role; a member then keeps it while they have either.

		Members who already have the role here get the other one now, in the background. You see how far it is. What the bot misses while it's offline, it gives within an hour after.

		The bot doesn't keep a list of who got a role from it. So a member who loses the role here also loses the other one if staff there gave it by hand, and nobody loses a role because you make or remove a pair.

		If members verify with AgeVerifier in the other server, pick that role there with `/network verified` first. They then get synced roles after they verified.

		Roles that make someone staff can't be synced: roles with staff permissions or a staff group. The verified role, roles managed by Discord or a bot, and roles that boosters made can't be either. A server can have 25 pairs.

		**Permissions:**
		- Server owner, in the home server
		- Premium
		- Me: Manage Roles in the other server, with my highest role above the one I give
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		client = interaction.client
		try :
			pair = await RoleSync.add_pair(client, interaction.user, home_role, _id(server), _id(target_role))
		except Refused as refused :
			await tell(interaction, refused)
			return
		guild = client.get_guild(pair.target_server_id)
		made = f"{home_role.mention} now gives **{safe_name(_role_name(guild, pair.target_role_id))}** in **{safe_name(guild.name)}**."
		if RoleSync.verified_id(guild.id) is None :
			made += ("\n-# Do members have to verify there first? Then pick the verified role with `/network verified` in that "
			         "server.")

		async def show(text: str) -> None :
			await interaction.edit_original_response(content=fit(f"{made}\n\n{text}"),
			                                         allowed_mentions=discord.AllowedMentions.none())

		try :
			job = await RoleSync.sync_now(client, pair.network_id, pair.target_server_id, show)
		except Networks.Paused as why :
			await show(f"⚠️ {why}")
			return
		await show(f"Members who get a role there now: {job.total}. This runs in the background." if job.total else job.result())

	@rolesync.command(name="remove", description="Remove a role pair; members keep their roles")
	@app_commands.describe(pair="The pair to remove")
	@app_commands.autocomplete(pair=_pairs)
	async def rolesync_remove(self, interaction: discord.Interaction, pair: str) :
		"""
		Removes a role pair, in the home server. Members keep the role they have in the other server, because the bot can't tell who got it from the pair.

		**Permissions:**
		- Server owner, in the home server
		"""
		try :
			RoleSync.remove_pair(interaction.client, interaction.user, _id(pair))
		except Refused as refused :
			await tell(interaction, refused)
			return
		await say(interaction, f"Removed the role pair. {STAYS}")

	@rolesync.command(name="list", description="Show the role pairs and what is wrong with them")
	async def rolesync_list(self, interaction: discord.Interaction) :
		"""
		Shows every role pair of the network, in the home server, and why a pair doesn't work if there is a problem.

		It also counts members who have the other role without a role here that gives it. Staff there gave it to them, or they lost the role here while the bot was offline or the network was paused. The bot can't tell which, so it leaves them alone.

		**Permissions:**
		- Server owner, in the home server
		"""
		try :
			pairs = RoleSync.pairs_of(interaction.user)
		except Refused as refused :
			await tell(interaction, refused)
			return
		if not pairs :
			await say(interaction, "There are no role pairs yet. Make one with `/network rolesync add`.")
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		lines, server_id = [], None
		for pair in sorted(pairs, key=lambda row : row.target_server_id) :
			if pair.target_server_id != server_id :
				server_id = pair.target_server_id
				lines += self._server_lines(interaction.client, server_id)
			lines += self._pair_lines(interaction.client, interaction.guild, pair, pairs)
		for page in pages(lines) :
			await say(interaction, page)

	@staticmethod
	def _server_lines(bot, server_id: int) -> list[str] :
		guild = bot.get_guild(server_id)
		why = RoleSync.verified_problem(guild) if guild else None
		return [f"**{Networks.name_of(bot, server_id)}**", *([f"⚠️ {why}"] if why else [])]

	@staticmethod
	def _pair_lines(bot, home: discord.Guild, pair: RoleSyncPairs, pairs: list[RoleSyncPairs]) -> list[str] :
		guild = bot.get_guild(pair.target_server_id)
		lines = [f"- **{safe_name(_role_name(home, pair.home_role_id))}** here gives "
		         f"**{safe_name(_role_name(guild, pair.target_role_id))}** there"]
		if why := RoleSync.pair_problem(home, guild, pair) :
			lines.append(f"  - ⚠️ {why}")
		if guild and (count := RoleSync.without_home_role(home, guild, pair, pairs)) :
			lines.append(f"  - Members who have it there without a role here that gives it: {count}")
		return lines

	@app_commands.command(name="verified", description="Choose the role members need here before they get synced roles")
	@app_commands.describe(role="The role members get when they're verified (leave empty if they don't have to verify)")
	async def verified(self, interaction: discord.Interaction, role: discord.Role | None = None) :
		"""
		Sets the verified role of this server. Members only get roles from the network here once they have it, so AgeVerifier can verify them first. It also can't be in a role pair. Leave `role` empty if members don't have to verify here; members who were waiting then get their roles within an hour.

		If the role is deleted, nobody gets synced roles here until you pick another one. A member who loses the verified role keeps the roles they have.

		**Permissions:**
		- Server owner
		"""
		try :
			RoleSync.set_verified(interaction.user, role)
		except Refused as refused :
			await tell(interaction, refused)
			return
		await say(interaction, f"Members here get roles from the network once they have {role.mention}." if role else
		                       "Members here get roles from the network without having to verify first.")

	# == Announcements ==

	@app_commands.command(name="channel", description="Choose where announcements from the network go in this server")
	@app_commands.describe(channel="The channel for announcements (leave empty to get none here)")
	@StaffScopes.require_scope(StaffScopes.ANNOUNCE)
	async def channel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None) :
		"""
		Sets the channel where this server gets announcements from its network. Every server picks its own; a server without one gets no announcements. Run this in the home server too, if it should get them.

		**Permissions:**
		- Administrator, or a staff group that can post network announcements
		- Me: View Channel and Send Messages in that channel, and Embed Links for announcements with an embed
		"""
		try :
			Announcements.set_channel(interaction.user, channel)
		except Refused as refused :
			await tell(interaction, refused)
			return
		await say(interaction, f"Announcements from the network go to {channel.mention}." if channel else
		                       "This server no longer gets announcements from the network.")

	@app_commands.command(name="announce", description="[PREMIUM] Post an announcement in every server of the network")
	@AccessControl().check_premium()
	@StaffScopes.require_scope(StaffScopes.ANNOUNCE)
	async def announce(self, interaction: discord.Interaction) :
		"""
		Writes one announcement for every server in the network, from the home server. You fill in a text, the name of a saved embed from this server, or both. `{server}` becomes the name of the server that gets it, and `{member_count}` how many members it has.

		You see a preview first, and which servers can't get it and why. You can change the words for single servers. Nothing is posted until you press the button. After that you get a list of where it was posted and where not.

		Announcements never ping anyone, and the bot doesn't store them. Each server chooses its channel with `/network channel`.

		**Permissions:**
		- Administrator, or a staff group that can post network announcements, in the home server
		- Premium
		- Me: View Channel and Send Messages in each announcement channel, and Embed Links for an embed
		"""
		try :
			network = Announcements.sender_network(interaction.user)
		except Refused as refused :
			await tell(interaction, refused)
			return
		await interaction.response.send_modal(ask_first(Announcements.Announcement(interaction.client, network)))


async def setup(bot: Bot) :
	await bot.add_cog(NetworkCommands(bot))
