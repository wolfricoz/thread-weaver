"""A pretend server for the tests of the routes that set up modules (api/helpers/setup.py), and the checks that every
group of routes must pass: SetupApiTests runs them for the CALLS a test class lists.

There are two servers with the same owner and staff. OTHER_* are the second one's IDs: a request about the first
server must never reach them.
"""
import itertools
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import delete

import api
from classes.kernel import Modules, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.logging.LogRouter import LogRouter
from database.database import Config
from database.transactions.DatabaseTransactions import DatabaseTransactions
from database.transactions.ServerTransactions import ServerTransactions
from tests.test_modules import test_api_config as api_base

GUILD, OTHER = api_base.GUILD, 1199
# STAFF has every permission but isn't the owner; MEMBER has none; STRANGER isn't on the server.
OWNER, STAFF, MEMBER, STRANGER, BOT = 11, 12, 13, 14, 99
TEXT, FORUM, VOICE, CATEGORY, THREAD = 201, 202, 203, 204, 205
ROLE, STAFF_ROLE, HIGH_ROLE, BOT_ROLE = 301, 302, 303, 304
TAG_A, TAG_B = 401, 402
OTHER_TEXT, OTHER_FORUM, OTHER_ROLE, OTHER_THREAD = 1201, 1202, 1301, 1205
NOWHERE = 999999
HUGE = 2 ** 70
# Routes of the core, which has no switch.
CORE = ("/settings/", "/embeds/", "/config/")


class FakeGuild :
	"""The parts of a discord.Guild that setting up a module uses."""

	def __init__(self, guild_id, owner_id) :
		self.id, self.name, self.owner_id, self.unavailable = guild_id, f"Server {guild_id}", owner_id, False
		self.channels, self.roles, self.members, self.threads, self.emojis = [], [], [], [], []
		self.fetch_member = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "Unknown Member"))
		self.fetch_channel = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "Unknown Channel"))
		self.member_count = 3
		self.self_role = None  # the role Discord makes for the bot

	@property
	def me(self) :
		return self.get_member(BOT)

	@property
	def _members(self) :
		"""What discord.Role.members reads."""
		return {found.id : found for found in self.members}

	@property
	def owner(self) :
		return self.get_member(self.owner_id)

	@property
	def default_role(self) :
		return self.get_role(self.id)

	@property
	def categories(self) :
		return [c for c in self.channels if isinstance(c, discord.CategoryChannel)]

	@property
	def text_channels(self) :
		return [c for c in self.channels if isinstance(c, discord.TextChannel)]

	def get_channel(self, i) :
		return discord.utils.get(self.channels, id=i)

	def get_channel_or_thread(self, i) :
		return self.get_channel(i) or self.get_thread(i)

	def get_thread(self, i) :
		return discord.utils.get(self.threads, id=i)

	def get_role(self, i) :
		return discord.utils.get(self.roles, id=i)

	def get_member(self, i) :
		return discord.utils.get(self.members, id=i)

	def get_emoji(self, i) :
		return None


def role(guild, role_id, position, permissions=0, **data) :
	made = discord.Role(guild=guild, state=MagicMock(), data={
		"id" : role_id, "name" : f"role{role_id}", "permissions" : str(permissions), "position" : position, "color" : 0,
		"colors" : {"primary_color" : 0}, "hoist" : False, "managed" : False, "mentionable" : False, "flags" : 0} | data)
	guild.roles.append(made)
	return made


def channel(guild, kind, channel_id, **extra) :
	made = MagicMock(spec=kind)
	made.id, made.guild, made.name, made.mention = channel_id, guild, f"channel{channel_id}", f"<#{channel_id}>"
	made.category_id = made.category = None
	made.overwrites, made.threads = {}, []
	made.overwrites_for = lambda target : discord.PermissionOverwrite()
	made.type = {discord.TextChannel : discord.ChannelType.text, discord.ForumChannel : discord.ChannelType.forum,
	             discord.VoiceChannel : discord.ChannelType.voice, discord.CategoryChannel : discord.ChannelType.category,
	             discord.Thread : discord.ChannelType.public_thread}[kind]
	made.permissions_for = lambda who : discord.Permissions.all() if who.id == BOT else getattr(
		who, "guild_permissions", discord.Permissions.none())
	for name, value in extra.items() :
		setattr(made, name, value)
	(guild.threads if kind is discord.Thread else guild.channels).append(made)
	return made


def forum(guild, channel_id, *tags) :
	made = channel(guild, discord.ForumChannel, channel_id, available_tags=[
		SimpleNamespace(id=tag_id, name=name, moderated=False, emoji=None) for tag_id, name in tags])
	made.get_tag = lambda i : discord.utils.get(made.available_tags, id=i)
	numbers = itertools.count(5000)

	async def create_tag(*, name, **_) :
		made.available_tags.append(SimpleNamespace(id=next(numbers), name=name, moderated=True, emoji=None))
		return made.available_tags[-1]

	made.create_tag = AsyncMock(side_effect=create_tag)
	return made


def member(guild, user_id, permissions, roles, bot=False) :
	made = MagicMock(spec=discord.Member)
	made.id, made.guild, made.mention, made.bot, made.name = user_id, guild, f"<@{user_id}>", bot, f"user{user_id}"
	made.guild_permissions = permissions
	made.roles = [guild.default_role, *roles]
	made.top_role = max(made.roles)
	made._roles = discord.utils.SnowflakeList([found.id for found in roles])
	made.get_role = lambda i : discord.utils.get(made.roles, id=i)
	guild.members.append(made)
	return made


def make_guild(guild_id, base=0) :
	guild = FakeGuild(guild_id, OWNER)
	role(guild, guild_id, 0)
	low, staff = role(guild, ROLE + base, 1), role(guild, STAFF_ROLE + base, 5)
	high, bots = role(guild, HIGH_ROLE + base, 8), role(guild, BOT_ROLE + base, 9)
	member(guild, OWNER, discord.Permissions.all(), [high])
	member(guild, STAFF, discord.Permissions.all(), [staff])
	member(guild, MEMBER, discord.Permissions.none(), [low])
	member(guild, BOT, discord.Permissions.all(), [bots], bot=True)
	text = channel(guild, discord.TextChannel, TEXT + base)
	forum(guild, FORUM + base, (TAG_A + base, "Bug"), (TAG_B + base, "Idea"))
	channel(guild, discord.VoiceChannel, VOICE + base)
	channel(guild, discord.CategoryChannel, CATEGORY + base, channels=[], text_channels=[])
	channel(guild, discord.Thread, THREAD + base, parent=text, parent_id=text.id, archived=False)
	return guild


class SetupApiTestCase(api_base.ApiTestCase) :
	"""Two servers with everything switched on. Requests come from the owner unless they say otherwise."""

	def setUp(self) :
		super().setUp()
		ServerTransactions().add(OTHER, "Owner", "Other server", 10, "")
		self.guild, self.other = make_guild(GUILD), make_guild(OTHER, 1000)
		guilds = {GUILD : self.guild, OTHER : self.other}
		self.app.state.bot = SimpleNamespace(get_guild=guilds.get)
		premium = patch.object(AccessControl(), "premium", [GUILD, OTHER])
		premium.start()
		self.addCleanup(premium.stop)
		self.addCleanup(LogRouter.reset)
		self.addCleanup(StaffScopes.clear_cache)
		LogRouter.reset()
		StaffScopes.clear_cache()
		self.switch_modules(True, *guilds)

	def switch_modules(self, enabled, *guild_ids) :
		"""All of them at once: Modules.set_enabled() needs several queries for each."""
		with DatabaseTransactions().createsession() as session :
			session.execute(delete(Config).where(Config.guild.in_(guild_ids), Config.key.like("MODULE%")))
			session.add_all(Config(guild=guild_id, key=module.key, value="ENABLED" if enabled else "DISABLED")
			                for guild_id in guild_ids for module in Modules.switchable())
			session.commit()
		ConfigData().data.clear()

	def ask(self, method, path, body=None, user=OWNER, **kwargs) :
		return self.call(method, path, body, query="" if user is None else f"user_id={user}", **kwargs)

	def ok(self, method, path, body=None, user=OWNER, status=None) :
		"""The answer of a request that must work."""
		got, answer = self.ask(method, path, body, user)
		self.assertEqual(got, status or (201 if method == "POST" else 200), answer)
		return answer

	def refused(self, method, path, body=None, user=OWNER, status=422, says="") :
		got, answer = self.ask(method, path, body, user)
		self.assertEqual(got, status, answer)
		self.assertIn(says, str(answer["detail"]))
		return answer


class SetupApiTests :
	"""What every group of routes must pass. A test class lists its routes and calls check_all_routes()."""
	ROUTERS: tuple[str, ...] = ()
	# (method, path, body) for every route, with IDs of the first server that needn't have a record.
	CALLS: list[tuple] = []
	# Requests about the first server that name something of the second. They must all answer 404.
	FOREIGN: list[tuple] = []

	def check_all_routes(self) :
		self._every_route_is_in_the_list()
		self._the_token_is_needed()
		self._who_is_asking_is_needed()
		self._an_unknown_server()
		self._ids_that_are_too_large()
		self._nothing_of_another_server()
		self._a_module_that_is_off_is_not_changed()

	def _every_route_is_in_the_list(self) :
		routes = [(method, route.path) for name in self.ROUTERS for route in getattr(api, name).routes
		          for method in route.methods]
		self.assertEqual(len(self.CALLS), len(routes), sorted(routes))
		for method, path, _ in self.CALLS :
			matching = [route for name in self.ROUTERS for route in getattr(api, name).routes
			            if method in route.methods and route.path_regex.match(path)]
			self.assertTrue(matching, f"{method} {path}")

	def _the_token_is_needed(self) :
		for method, path, body in self.CALLS :
			with self.subTest(f"{method} {path}") :
				self.assertEqual(self.ask(method, path, body, token=None)[0], 401)
				self.assertEqual(self.ask(method, path, body, token="wrong")[0], 403)
				self.assertEqual(self.ask(method, path, body, client="203.0.113.5")[0], 403)

	def _who_is_asking_is_needed(self) :
		for method, path, body in self.CALLS :
			with self.subTest(f"{method} {path}") :
				for user in (None, "", "abc", "0", "-5", HUGE, "%C2%B2") :
					self.refused(method, path, body, user=user, says="user_id")
				self.refused(method, path, body, user=STRANGER, status=403, says="isn't a member")
				self.refused(method, path, body, user=MEMBER, status=403, says="allowed to do this")

	def _a_module_that_is_off_is_not_changed(self) :
		self.switch_modules(False, GUILD)
		for method, path, body in self.CALLS :
			with self.subTest(f"{method} {path}") :
				status, answer = self.ask(method, path, body)
				if method == "GET" :
					self.assertEqual(status, 200, answer)
				elif not path.startswith(CORE) :
					self.assertEqual(status, 409, answer)

	def _an_unknown_server(self) :
		for method, path, body in self.CALLS :
			with self.subTest(f"{method} {path}") :
				self.refused(method, path.replace(str(GUILD), "555"), body, status=404, says="Guild not found")

	def _nothing_of_another_server(self) :
		self.make_foreign()
		before = self.foreign_state()
		for method, path, body in self.FOREIGN :
			with self.subTest(f"{method} {path} {body}") :
				self.refused(method, path, body, status=404, says="not found")
		self.assertEqual(self.foreign_state(), before)

	def _ids_that_are_too_large(self) :
		"""They don't fit in the database, so they must be refused before it is asked."""
		for method, path, body in self.CALLS :
			*start, last = path.split("/")
			if len(start) > 2 and last.isdecimal() :
				with self.subTest(f"{method} {path}") :
					self.assertIn(self.ask(method, "/".join([*start, str(HUGE)]), body)[0], (404, 422))

	def make_foreign(self) :
		"""Gives the second server the records that FOREIGN names."""

	def foreign_state(self) :
		"""What the second server has, to see that nothing changed."""
