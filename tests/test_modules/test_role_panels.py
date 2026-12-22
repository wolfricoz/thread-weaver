"""Tests for building role panels and their persistent components (classes/roles/RolePanels.py, /rolepanel,
views/roles/RolePanelView.py, overhaul items 05-1 and 05-2). What picks do is in test_role_panel_modes.py.

The server is made of real discord.py objects, and a click goes through discord.py's own view store, filled only with
what main.py registers at boot, as after a restart. Discord's side (messages, role changes) is faked. Runs against the
test database, and the queue is drained by hand.
"""
import ast
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands
from discord.components import _component_factory
from discord.ui.view import ViewStore

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging.LogRouter import LogCategory, LogRouter  # noqa: E402
from classes.roles import RolePanels, RolePicks  # noqa: E402
from classes.roles.RolePanels import PanelError  # noqa: E402
from classes.roles.RolePicks import BUTTONS, DROPDOWN, MAX, NORMAL, UNIQUE  # noqa: E402
from database.transactions.RolePanelTransactions import RolePanelTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.StaffScopeTransactions import StaffScopeTransactions  # noqa: E402
from modules.RolePanels import RolePanelCommands, _options, _panels  # noqa: E402
from views.roles.RolePanelView import RolePanelButton, RolePanelSelect, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUILD, OTHER_GUILD, BOT, OWNER, STAFF, MEMBER = 1501, 1502, 1, 2, 3, 4
RED, BLUE, GREEN, KEY, STAFF_ROLE, ABOVE_STAFF, BOT_ROLE, ABOVE_BOT, BOOSTER = 11, 12, 13, 14, 15, 16, 17, 18, 19
CHANNEL, OTHER_CHANNEL = 101, 102
# Emoji ids need at least 13 digits to be read as one.
EMOJI, OTHER_EMOJI = 10 ** 17, 10 ** 17 + 1


def http_error(status: int, kind=discord.HTTPException) :
	return kind(SimpleNamespace(status=status, reason="no"), {"code" : 0, "message" : "no"})


class Server :
	"""A server of real discord.py objects. `roles` is what Discord knows; the cache stays as it was."""

	def __init__(self) :
		self.state = MagicMock(self_id=BOT, member_cache_flags=discord.MemberCacheFlags.all())
		self.state.store_user = lambda data, **_ : discord.User(state=self.state, data=data)
		self.state.user.id = BOT
		self.state.get_emoji = lambda emoji_id : self.emoji if emoji_id == EMOJI else None
		http = self.state.http
		http.get_member = AsyncMock(side_effect=lambda guild_id, member_id : self.member_data(member_id))
		http.add_role = AsyncMock(side_effect=self.add_role)
		http.remove_role = AsyncMock(side_effect=self.remove_role)
		self.errors = {}  # role id: what Discord answers
		self.roles = {BOT : [BOT_ROLE], OWNER : [], STAFF : [STAFF_ROLE], MEMBER : []}
		positions = [(RED, "Red"), (BLUE, "Blue"), (GREEN, "Green"), (KEY, "Key"), (STAFF_ROLE, "Staff"),
		             (ABOVE_STAFF, "Above staff"), (BOT_ROLE, "Bot"), (ABOVE_BOT, "Above bot")]
		roles = [self.role(role_id, name, place) for place, (role_id, name) in enumerate(positions, start=1)]
		self.guild = discord.Guild(state=self.state, data={"id" : GUILD, "name" : "Test", "owner_id" : OWNER, "roles" : [
			self.role(GUILD, "@everyone", 0, view_channel=True, send_messages=True), *roles,
			self.role(BOOSTER, "Booster", 1, managed=True)]})
		self.emoji = MagicMock(guild=self.guild)
		self.permit(STAFF_ROLE, manage_roles=True)
		self.permit(BOT_ROLE, manage_roles=True, embed_links=True)
		for user_id in self.roles :
			self.guild._add_member(self.member(user_id))
		for channel_id, name in ((CHANNEL, "roles"), (OTHER_CHANNEL, "other")) :
			self.guild._add_channel(discord.TextChannel(state=self.state, guild=self.guild, data={
				"id" : channel_id, "name" : name, "type" : 0, "position" : 0, "permission_overwrites" : []}))

	@staticmethod
	def role(role_id, name, position, managed=False, **permissions) :
		return {"id" : role_id, "name" : name, "position" : position, "color" : 0, "hoist" : False, "managed" : managed,
		        "colors" : {"primary_color" : 0, "secondary_color" : None, "tertiary_color" : None}, "flags" : 0,
		        "permissions" : str(discord.Permissions(**permissions).value), "mentionable" : False}

	def permit(self, role_id, **permissions) :
		self.guild.get_role(role_id)._permissions = discord.Permissions(**permissions).value

	def override(self, channel_id, role_id, **permissions) :
		allow = str(discord.Permissions(**permissions).value)
		self.guild.get_channel(channel_id)._fill_overwrites({"permission_overwrites" : [
			{"id" : role_id, "type" : 0, "allow" : allow, "deny" : "0"}]})

	def member_data(self, user_id) :
		return {"user" : {"id" : user_id, "username" : f"user{user_id}", "discriminator" : "0", "avatar" : None},
		        "roles" : list(self.roles[user_id]), "joined_at" : None, "deaf" : False, "mute" : False, "flags" : 0}

	def member(self, user_id) :
		return discord.Member(guild=self.guild, state=self.state, data=self.member_data(user_id))

	def add_role(self, guild_id, user_id, role_id, reason=None) :
		if role_id in self.errors :
			raise self.errors[role_id]
		self.roles[user_id].append(role_id)

	def remove_role(self, guild_id, user_id, role_id, reason=None) :
		if role_id in self.errors :
			raise self.errors[role_id]
		self.roles[user_id].remove(role_id)


class Click :
	"""A member's interaction: remembers what was answered, and fails if anything would be public."""

	def __init__(self, guild, user, **attributes) :
		self.guild, self.user, self.answers, self.acknowledged = guild, user, [], None
		self.done = False
		self.response = SimpleNamespace(is_done=lambda : self.done, defer=AsyncMock(side_effect=self._defer),
		                                edit_message=AsyncMock(side_effect=self._edit),
		                                send_message=AsyncMock(side_effect=self._send))
		self.followup = SimpleNamespace(send=AsyncMock(side_effect=self._followup))
		self.__dict__.update(attributes)

	def _defer(self, *, ephemeral, thinking) :
		assert ephemeral and not self.done
		self.done, self.acknowledged = True, "defer"

	def _edit(self, **message) :
		assert not self.done
		self.done, self.acknowledged = True, message

	def _send(self, text, *, ephemeral, allowed_mentions) :
		assert ephemeral and not self.done and not allowed_mentions.roles
		self.done = True
		self.answers.append(text)

	def _followup(self, text, *, ephemeral, allowed_mentions) :
		assert ephemeral and self.done and not allowed_mentions.roles
		self.answers.append(text)

	@property
	def answer(self) -> str :
		return "\n".join(self.answers)


class PanelTestCase(unittest.IsolatedAsyncioTestCase) :
	"""A server with the Roles module on, and Discord's messages faked."""

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "Test", 5, None)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)
		RolePicks.reset()
		Queue().clear()
		self.addCleanup(Queue().clear)
		self.rows = RolePanelTransactions()
		self.server = Server()
		self.guild = self.server.guild
		self.sent, self.edits, self.deleted = [], [], []
		self.on_edit = None  # an error, for when Discord refuses

		async def send(channel, **message) :
			self.sent.append((channel.id, message))
			return SimpleNamespace(id=9000 + len(self.sent), jump_url="link")

		async def edit(message, **changes) :
			if self.on_edit :
				raise self.on_edit
			self.edits.append((message.id, changes))

		async def delete(message) :
			if self.on_edit :
				raise self.on_edit
			self.deleted.append(message.id)

		for patcher in (patch.dict(ConfigData().data, {str(GUILD) : {Modules.get(Modules.ROLES).key : "ENABLED"}}),
		                patch.object(discord.TextChannel, "send", send), patch.object(discord.PartialMessage, "edit", edit),
		                patch.object(discord.PartialMessage, "delete", delete),
		                patch.object(RolePicks.PermissionNotice, "notify", new=AsyncMock())) :
			started = patcher.start()
			self.addCleanup(patcher.stop)
		self.notice = started
		patcher = patch.object(LogRouter, "post", return_value=True)
		self.log = patcher.start()
		self.addCleanup(patcher.stop)

	def by(self, user_id=OWNER) -> discord.Member :
		return self.server.member(user_id)

	def panel(self, *roles, style=BUTTONS, mode=NORMAL, limit=None, required=None) :
		"""A posted panel with these roles."""
		panel = RolePanels.create(self.by(), self.guild.get_channel(CHANNEL), "Colours", "", style, mode, limit,
		                          required and self.guild.get_role(required))
		for role_id in roles :
			self.rows.put_option(panel.id, role_id, label=self.guild.get_role(role_id).name)
		self.rows.update(panel.id, message_id=9000)
		return self.rows.get(panel.id)

	async def drain(self) :
		while not Queue().empty() :
			await Queue().start()

	async def click(self, panel, *labels, user=MEMBER, drain=True, **attributes) -> Click :
		"""A member picks these on the posted message, which the bot last drew before a restart."""
		_, view = render(self.guild, panel, self.rows.options(panel.id))
		components = [_component_factory(row) for row in view.to_components()]
		parts = [part for row in components for part in row.children]
		if isinstance(parts[0], discord.SelectMenu) :
			custom_id = parts[0].custom_id
			data = {"values" : [option.value for option in parts[0].options if option.label in labels]}
		else :
			custom_id, data = next(part.custom_id for part in parts if part.label == labels[0]), {}
		return await self.dispatch(parts[0].type.value, custom_id, data, components, user, drain, **attributes)

	async def dispatch(self, kind, custom_id, data, components, user=MEMBER, drain=True, **attributes) -> Click :
		message = SimpleNamespace(id=9000, components=components, interaction_metadata=None, flags=discord.MessageFlags())
		click = Click(self.guild, self.by(user), data=data | {"custom_id" : custom_id, "component_type" : kind},
		              message=message, extras={})
		click.__dict__.update(attributes)
		store = ViewStore(self.server.state)  # empty, as after a restart
		store.add_dynamic_items(RolePanelButton, RolePanelSelect)
		store.dispatch_view(kind, custom_id, click)
		for task in list(store._ViewStore__tasks) :
			await task
		if drain :
			await self.drain()
		return click

	def command(self, name, user=OWNER) :
		"""Runs a command as this member; returns its private answer."""
		async def run(*args, **kwargs) :
			cog = RolePanelCommands(None)
			click = Click(self.guild, self.by(user), channel=self.guild.get_channel(CHANNEL))
			await getattr(RolePanelCommands, name).callback(cog, click, *args, **kwargs)
			return click.answer

		return run


class TestComponents(PanelTestCase) :

	async def test_buttons_work_after_a_restart(self) :
		panel = self.panel(RED, BLUE)
		click = await self.click(panel, "Blue")
		self.assertEqual(self.server.roles[MEMBER], [BLUE])
		self.assertEqual(click.answer, "Added: **Blue**")

	async def test_dropdown_works_after_a_restart(self) :
		panel = self.panel(RED, BLUE, GREEN, style=DROPDOWN)
		click = await self.click(panel, "Red", "Green")
		self.assertEqual(self.server.roles[MEMBER], [RED, GREEN])
		self.assertIn("view", click.acknowledged, "drawn again, so the same choice can be picked twice in a row")

	def test_main_registers_the_components(self) :
		"""main.py can't be imported in a test (it starts the bot), so its code is checked."""
		with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as file :
			hook = next(node for node in ast.walk(ast.parse(file.read()))
			            if isinstance(node, ast.AsyncFunctionDef) and node.name == "setup_hook")
		calls = {ast.unparse(node) for node in ast.walk(hook) if isinstance(node, ast.Call)}
		self.assertIn("bot.add_dynamic_items(RolePanelButton, RolePanelSelect)", calls)

	async def test_twenty_five_roles(self) :
		panel = self.panel()
		for number in range(25) :
			self.rows.put_option(panel.id, 500 + number, label=f"Role {number}", description="d" * 100)
		options = self.rows.options(panel.id)
		embed, view = render(self.guild, panel, options)
		self.assertEqual([len(row["components"]) for row in view.to_components()], [5] * 5)
		self.rows.update(panel.id, style=DROPDOWN, description="x" * 2000)
		embed, view = render(self.guild, self.rows.get(panel.id), options)
		self.assertEqual(len(view.to_components()[0]["components"][0]["options"]), 25)
		self.rows.update(panel.id, style=BUTTONS)
		embed, view = render(self.guild, self.rows.get(panel.id), options)
		self.assertLessEqual(len(embed.description), 4096)
		self.assertIn("Pick a role to get it", embed.description, "the explanation always fits")

	async def test_a_deleted_role_or_emoji_doesnt_break_the_panel(self) :
		panel = self.panel(RED, BLUE)
		self.rows.put_option(panel.id, RED, emoji=f"<:a:{EMOJI}>")
		self.rows.put_option(panel.id, BLUE, emoji=f"<:gone:{OTHER_EMOJI}>")
		self.guild._remove_role(RED)
		_, view = render(self.guild, panel, self.rows.options(panel.id))
		red, blue = view.to_components()[0]["components"]
		self.assertEqual((red["label"], red["disabled"], red["emoji"]["id"]), ("Red (unavailable)", True, EMOJI))
		self.assertNotIn("emoji", blue)

	async def test_a_panel_that_is_gone_or_from_another_server(self) :
		panel = self.panel(RED)
		option, = self.rows.options(panel.id)
		_, view = render(self.guild, panel, [option])
		components = [_component_factory(row) for row in view.to_components()]
		self.rows.update(panel.id, server_id=OTHER_GUILD)
		click = await self.dispatch(2, f"fm:role:{panel.id}:{option.id}", {}, components)
		self.assertIn("no longer exists", click.answer)
		self.rows.delete(panel.id)
		click = await self.dispatch(2, f"fm:role:{panel.id}:{option.id}", {}, components)
		self.assertIn("no longer exists", click.answer)
		self.assertEqual(self.rows.options(panel.id), [])
		self.assertEqual(self.server.roles[MEMBER], [])


class TestStorage(PanelTestCase) :

	def order(self, panel) :
		options = self.rows.options(panel.id)
		self.assertEqual([option.position for option in options], list(range(1, len(options) + 1)))
		return [option.role_id for option in options]

	def test_order(self) :
		panel = self.panel(RED, BLUE, GREEN)
		self.rows.put_option(panel.id, GREEN, position=1)
		self.assertEqual(self.order(panel), [GREEN, RED, BLUE])
		self.rows.put_option(panel.id, KEY, position=2, label="Key")
		self.assertEqual(self.order(panel), [GREEN, KEY, RED, BLUE])
		self.rows.put_option(panel.id, GREEN, position=25)
		self.assertEqual(self.order(panel), [KEY, RED, BLUE, GREEN])
		self.rows.remove_option(panel.id, self.rows.options(panel.id)[1].id)
		self.assertEqual(self.order(panel), [KEY, BLUE, GREEN])

	def test_panels_with_a_role(self) :
		gives, needs, _ = self.panel(RED), self.panel(BLUE, required=RED), self.panel(GREEN)
		self.assertEqual([p.id for p in self.rows.with_role(GUILD, RED)], [gives.id, needs.id])
		self.assertEqual(self.rows.with_role(OTHER_GUILD, RED), [])


class TestRoleChecks(PanelTestCase) :

	async def add(self, role_id, user=OWNER) :
		return await self.command("add_role", user)(str(self.draft.id), self.guild.get_role(role_id))

	def setUp(self) :
		super().setUp()
		self.draft = self.panel()

	def on_panel(self) :
		return [option.role_id for option in self.rows.options(self.draft.id)]

	async def test_roles_the_bot_cant_give(self) :
		for role_id, reason in ((ABOVE_BOT, "highest role"), (BOT_ROLE, "highest role"), (BOOSTER, "only Discord"),
		                        (GUILD, "Everyone already")) :
			self.assertIn(reason, await self.add(role_id))
		self.server.permit(BOT_ROLE)
		self.assertIn("Manage Roles", await self.add(RED))
		self.assertEqual(self.on_panel(), [])

	async def test_roles_with_staff_powers(self) :
		for permission in ("administrator", "ban_members", "mention_everyone", "manage_messages") :
			self.server.permit(RED, **{permission : True})
			self.assertIn("**Red** has", await self.add(RED), permission)
		self.server.permit(RED)
		self.server.override(CHANNEL, RED, manage_roles=True)
		self.assertIn(f"in <#{CHANNEL}>", await self.add(RED))
		self.server.override(CHANNEL, RED, view_channel=True)
		StaffScopeTransactions().set_role(GUILD, RED, StaffScopes.MODERATOR, "", None)
		StaffScopes.clear_cache()
		self.assertIn("staff group", await self.add(RED))
		StaffScopeTransactions().remove_role(GUILD, RED)
		StaffScopes.clear_cache()
		self.assertEqual(self.on_panel(), [])
		self.assertIn("Added", await self.add(RED), "seeing a channel is fine")

	async def test_only_roles_below_your_own(self) :
		self.server.permit(STAFF_ROLE)
		self.server.permit(GUILD, manage_roles=True)
		for role_id in (ABOVE_STAFF, STAFF_ROLE) :
			self.assertIn("not below your highest role", await self.add(role_id, STAFF))
		self.assertEqual(self.on_panel(), [])
		self.assertIn("Added", await self.add(GREEN, STAFF))
		self.assertIn("Added", await self.add(ABOVE_STAFF, OWNER), "the owner can")

	async def test_limits_on_a_higher_role_cant_be_lifted(self) :
		"""Staff can't change or move a panel the owner put a higher role on, and then pick that role."""
		self.rows.put_option(self.draft.id, ABOVE_STAFF, label="Above staff")
		self.rows.update(self.draft.id, required_role_id=KEY)
		value, everyone = str(self.draft.id), self.guild.default_role
		self.assertIn("not below your highest role", await self.command("edit", STAFF)(value, required_role=everyone))
		self.assertIn("not below your highest role", await self.command("post", STAFF)(value))
		self.assertEqual((self.rows.get(self.draft.id).required_role_id, self.sent), (KEY, []))
		self.assertIn("up to date", await self.command("edit")(value, required_role=everyone))
		self.assertIsNone(self.rows.get(self.draft.id).required_role_id)

	async def test_at_most_twenty_five(self) :
		for number in range(25) :
			self.rows.put_option(self.draft.id, 500 + number, label="x")
		self.assertIn("25 roles", await self.add(RED))

	async def test_emoji(self) :
		for good, stored in (("🔴", "🔴"), ("👩🏽‍💻", "👩🏽‍💻"), ("🇳🇱", "🇳🇱"), ("1️⃣", "1️⃣"), ("❤️", "❤️"),
		                     (f"<a:mine:{EMOJI}>", f"<a:mine:{EMOJI}>")) :
			self.assertEqual(RolePanels.clean_emoji(self.guild, good), stored)
		for bad in ("red", ":red:", f"<:theirs:{OTHER_EMOJI}>", "1", "é", "🔴 red") :
			with self.assertRaises(PanelError, msg=bad) :
				RolePanels.clean_emoji(self.guild, bad)


class TestCommands(PanelTestCase) :

	async def test_build_post_change_and_delete(self) :
		answer = await self.command("create", STAFF)("Colours", "Pick\\nsome", mode=app_commands.Choice(name="", value=MAX), limit=2)
		panel, = self.rows.for_server(GUILD)
		self.assertIn(f"(#{panel.id})", answer)
		self.assertEqual((panel.description, panel.mode, panel.max_roles, panel.created_by), ("Pick\nsome", MAX, 2, STAFF))
		value = str(panel.id)
		self.assertIn("Add a role first", await self.command("post", STAFF)(value))
		self.assertIn("isn't posted yet", await self.command("add_role", STAFF)(value, self.guild.get_role(RED), emoji="🔴"))
		self.assertIn("Posted", await self.command("post", STAFF)(value))
		(channel, message), = self.sent
		self.assertEqual((channel, message["embed"].title), (CHANNEL, "Colours"))
		self.assertFalse(message["allowed_mentions"].roles)

		self.assertIn("up to date", await self.command("add_role", STAFF)(value, self.guild.get_role(BLUE), "Azure", position=1))
		message_id, changes = self.edits[-1]
		self.assertEqual(message_id, 9001)
		self.assertEqual([b["label"] for b in changes["view"].to_components()[0]["components"]], ["Azure", "Red"])
		self.assertIn("Changed", await self.command("add_role", STAFF)(value, self.guild.get_role(RED), description="Warm"))
		self.assertEqual([(o.label, o.emoji, o.description) for o in self.rows.options(panel.id)],
		                 [("Azure", None, None), ("Red", "🔴", "Warm")])
		await self.command("edit", STAFF)(value, title="Colors", style=app_commands.Choice(name="", value=DROPDOWN))
		self.assertEqual(self.edits[-1][1]["embed"].title, "Colors")

		for option in self.rows.options(panel.id) :
			self.assertIn("off the panel", await self.command("remove_role", STAFF)(value, str(option.id)))
		self.assertIsNone(self.edits[-1][1]["view"], "a panel without roles has no empty menu")
		self.assertIn("Members keep", await self.command("delete", STAFF)(value))
		self.assertEqual((self.deleted, self.rows.for_server(GUILD)), ([9001], []))
		self.assertTrue(all(c.args[1] == LogCategory.BOT_SETTINGS for c in self.log.call_args_list))
		self.assertGreaterEqual(self.log.call_count, 8)

	async def test_posting_again_moves_it(self) :
		panel = self.panel(RED)
		await self.command("post")(str(panel.id), self.guild.get_channel(OTHER_CHANNEL))
		self.assertEqual((self.sent[0][0], self.deleted), (OTHER_CHANNEL, [9000]))
		moved = self.rows.get(panel.id)
		self.assertEqual((moved.channel_id, moved.message_id), (OTHER_CHANNEL, 9001))
		self.on_edit = http_error(403, discord.Forbidden)
		self.assertIn(f"{GUILD}/{OTHER_CHANNEL}/9001", await self.command("post")(str(panel.id)), "the leftover is named")

	async def test_where_you_may_post(self) :
		panel = self.panel(RED)
		self.server.override(CHANNEL, BOT_ROLE)
		self.server.permit(BOT_ROLE, manage_roles=True)
		self.assertIn("Embed Links", await self.command("post")(str(panel.id)))
		self.server.permit(GUILD, view_channel=True)
		self.assertIn("can't post in", await self.command("post", STAFF)(str(panel.id)))
		self.assertEqual(self.sent, [])

	async def test_staff_group_limited_to_a_channel(self) :
		StaffScopeTransactions().set_role(GUILD, STAFF_ROLE, StaffScopes.ADMIN, StaffScopes.ROLE_PANELS, str(OTHER_CHANNEL))
		StaffScopes.clear_cache()
		panel = self.panel(RED)
		self.assertIn("can't change panels", await self.command("delete", STAFF)(str(panel.id)))
		self.assertIn("can't make panels", await self.command("create", STAFF)("Mine"))
		other = self.guild.get_channel(OTHER_CHANNEL)
		self.assertIn("Made", await self.command("create", STAFF)("Mine", channel=other))

	async def test_refused_input(self) :
		panel = str(self.panel(RED).id)
		limit = app_commands.Choice(name="", value=MAX)
		self.assertIn("Say how many", await self.command("create")("T", mode=limit))
		self.assertIn("only goes with", await self.command("create")("T", limit=3))
		self.assertIn("only goes with", await self.command("edit")(panel, limit=3))
		self.assertIn("something to change", await self.command("edit")(panel))
		for wrong in ("Colours", "0", "9" * 40, "²", "") :
			self.assertIn("from the list", await self.command("delete")(wrong))
		self.assertIn("from the list", await self.command("remove_role")(panel, "Red"))
		self.rows.update(int(panel), server_id=OTHER_GUILD)
		self.assertIn("from the list", await self.command("delete")(panel), "another server's panel")
		self.assertEqual(self.rows.for_server(GUILD), [])
		with patch.object(RolePanels, "MAX_PANELS", 0) :
			self.assertIn("can have 0", await self.command("create")("T"))

	async def test_changing_the_mode(self) :
		panel = self.panel(RED, mode=MAX, limit=3)
		await self.command("edit")(str(panel.id), limit=2)
		self.assertEqual(self.rows.get(panel.id).max_roles, 2)
		await self.command("edit")(str(panel.id), mode=app_commands.Choice(name="", value=UNIQUE))
		changed = self.rows.get(panel.id)
		self.assertEqual((changed.mode, changed.max_roles), (UNIQUE, None))

	async def test_message_gone_or_refused(self) :
		panel = self.panel(RED)
		self.on_edit = http_error(400)
		self.assertIn("emoji", await RolePanels.refresh(self.guild, panel.id))
		self.on_edit = http_error(503, discord.DiscordServerError)
		self.assertIn("out of date", await RolePanels.refresh(self.guild, panel.id))
		self.assertEqual(self.rows.get(panel.id).message_id, 9000)
		self.on_edit = http_error(404, discord.NotFound)
		self.assertIn("is gone", await RolePanels.refresh(self.guild, panel.id))
		self.assertIsNone(self.rows.get(panel.id).message_id)

	async def test_list_shows_what_doesnt_work(self) :
		self.assertIn("no role panels", await self.command("list_panels")())
		panel = self.panel(RED, BLUE, GREEN)
		self.guild._remove_role(RED)
		self.server.permit(BLUE, administrator=True)
		self.assertIn("**Colours**", await self.command("list_panels")())
		lines = (await self.command("list_panels")(str(panel.id))).split("\n")
		self.assertIn("was deleted", lines[2])
		self.assertIn("Administrator", lines[4])
		self.assertTrue(lines[5].endswith(f"<@&{GREEN}>"))

	async def test_autocomplete(self) :
		panel = self.panel(RED, BLUE)
		staff, member = (Click(self.guild, self.by(user), channel=self.guild.get_channel(CHANNEL),
		                       namespace=SimpleNamespace(panel=str(panel.id))) for user in (STAFF, MEMBER))
		self.assertEqual([c.value for c in await _panels(staff, "colo")], [str(panel.id)])
		self.assertEqual([c.name for c in await _options(staff, "b")], ["Blue"])
		self.assertEqual((await _panels(member, ""), await _options(member, "")), ([], []))

	def test_every_command_needs_the_scope(self) :
		commands = [c for c in RolePanelCommands(None).walk_app_commands() if isinstance(c, app_commands.Command)]
		self.assertEqual(len(commands), 7)
		for command in commands :
			check, = command.checks
			channel = self.guild.get_channel(CHANNEL)
			self.assertTrue(check(SimpleNamespace(guild=self.guild, user=self.by(STAFF), channel=channel)))
			self.assertFalse(check(SimpleNamespace(guild=self.guild, user=self.by(MEMBER), channel=channel)))
			self.assertTrue(re.search(r"Permissions:", command.callback.__doc__))


if __name__ == "__main__" :
	unittest.main()
