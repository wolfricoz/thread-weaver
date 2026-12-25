"""Pretend servers for the tests of server networks: a home server and two others with the same owner, and one server of
somebody else. Roles and members are made with the helpers of the dashboard's tests."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import delete

from classes.kernel import Modules, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogRouter
from classes.networks import Networks, RoleSync
from database.database import Config, create_bot_database, drop_bot_database
from database.transactions.DatabaseTransactions import DatabaseTransactions
from database.transactions.NetworkTransactions import NetworkTransactions
from database.transactions.ServerTransactions import ServerTransactions
from listeners.NetworkRoles import NetworkRoles
from tests.test_modules.api_helpers import BOT, FakeGuild, member, role

HOME, SHOP, CLUB, FOREIGN = 180, 280, 380, 480
OWNER, STRANGER, STAFF, SAM, ALEX = 11, 21, 12, 41, 42
BOT_POSITION = 9


def http_error(status: int) :
	kind = {403 : discord.Forbidden, 404 : discord.NotFound}.get(status, discord.HTTPException)
	return kind(SimpleNamespace(status=status, reason=""), "no")


class NetworkCase(unittest.IsolatedAsyncioTestCase) :
	"""Four servers with the module on. The home server has premium; nothing is linked yet."""

	def setUp(self) :
		create_bot_database()
		self.guilds = {}
		for guild_id, owner in ((HOME, OWNER), (SHOP, OWNER), (CLUB, OWNER), (FOREIGN, STRANGER)) :
			self.guilds[guild_id] = guild = FakeGuild(guild_id, owner)
			guild.chunked, guild.member_count = True, 10
			role(guild, guild_id, 0)
			member(guild, BOT, discord.Permissions.all(), [role(guild, guild_id + 9, BOT_POSITION)], bot=True)
			member(guild, owner, discord.Permissions.all(), []).pending = False
			ServerTransactions().add(guild_id, "owner", guild.name, 10, "")
		self.home, self.shop, self.club, self.foreign = self.guilds.values()
		# What Discord answers. Separate from guild.owner_id, which is what the bot heard last.
		self.owners = {guild_id : guild.owner_id for guild_id, guild in self.guilds.items()}
		self.bot = SimpleNamespace(guilds=list(self.guilds.values()), get_guild=self.guilds.get,
		                           wait_until_ready=AsyncMock(),
		                           fetch_guild=AsyncMock(side_effect=lambda i, **_ : SimpleNamespace(owner_id=self.owners[i])))
		self.listener = NetworkRoles(self.bot)
		self.start(patch.object(AccessControl(), "premium", [HOME]))
		self.post = self.start(patch.object(LogRouter, "post", MagicMock(return_value=True)))
		self.switch(True, *self.guilds)
		for forget in (Networks.reset, RoleSync.reset, StaffScopes.clear_cache, self.empty_queue, ConfigData().data.clear) :
			forget()
			self.addCleanup(forget)
		self.addCleanup(drop_bot_database)

	@staticmethod
	def empty_queue() -> None :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()

	def start(self, patcher) :
		self.addCleanup(patcher.stop)
		return patcher.start()

	def switch(self, on: bool, *guild_ids: int) -> None :
		key = Modules.get(Modules.NETWORKS).key
		with DatabaseTransactions().createsession() as session, session.begin() :
			session.execute(delete(Config).where(Config.guild.in_(guild_ids), Config.key == key))
			session.add_all(Config(guild=guild_id, key=key, value="ENABLED" if on else "DISABLED") for guild_id in guild_ids)
		ConfigData().data.clear()

	def premium(self, *guild_ids: int) -> None :
		AccessControl().premium[:] = guild_ids

	def sold(self, guild, to: int = STRANGER) -> None :
		"""The server gets another owner, and Discord tells the bot."""
		guild.owner_id = self.owners[guild.id] = to
		if guild.get_member(to) is None :
			member(guild, to, discord.Permissions.all(), []).pending = False

	def owner(self, guild=None) :
		guild = guild or self.home
		return guild.get_member(guild.owner_id)

	def person(self, guild, user_id: int = SAM, *roles, permissions=discord.Permissions.none()) :
		"""Someone on the server, whose roles really change."""
		made = member(guild, user_id, permissions, list(roles))
		made.pending = False

		async def add(given, reason=None) :
			made.roles.append(given)

		async def remove(taken, reason=None) :
			made.roles.remove(taken)

		made.add_roles, made.remove_roles = AsyncMock(side_effect=add), AsyncMock(side_effect=remove)
		return made

	def network(self, *members) :
		"""The home server's network, with these other servers in it."""
		made = NetworkTransactions().create("Bookshops", OWNER, HOME, OWNER)
		for guild in members :
			NetworkTransactions().add_member(made.id, guild.id, OWNER)
		return made

	def interaction(self, guild=None, user=None) :
		guild = guild or self.home
		made = MagicMock(guild=guild, guild_id=guild.id, user=user or self.owner(guild), client=self.bot)
		done = []
		made.response.is_done = lambda : bool(done)
		for name in ("send_message", "defer", "send_modal", "edit_message") :
			setattr(made.response, name, AsyncMock(side_effect=lambda *_, **__ : done.append(1)))
		made.followup.send, made.edit_original_response = AsyncMock(), AsyncMock()
		return made

	@staticmethod
	def answers(interaction) -> str :
		"""Everything the member got to read."""
		calls = [*interaction.response.send_message.call_args_list, *interaction.followup.send.call_args_list,
		         *interaction.edit_original_response.call_args_list]
		texts = [str(call.args[0]) for call in calls if call.args] + [str(call.kwargs.get("content", "")) for call in calls]
		for call in calls :
			embeds = [call.kwargs.get("embed"), *call.kwargs.get("embeds", ())]
			texts += [f"{embed.title} {embed.description}" for embed in embeds if embed is not None]
		return "\n".join(texts)

	async def run_command(self, command, interaction, **options) -> str :
		"""Runs a command of the cog the way Discord would, without its checks. Returns the answer."""
		await command.callback(self.cog, interaction, **options)
		return self.answers(interaction)

	async def drain(self) -> int :
		"""Runs the queue until it's empty. Returns how many tasks ran."""
		count = 0
		while not Queue().empty() :
			await Queue().start()
			count += 1
		return count

	def logged(self, guild=None) -> str :
		return "\n".join(call.args[2].text for call in self.post.call_args_list if guild is None or call.args[0] is guild)
