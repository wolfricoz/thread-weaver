"""Tests for ticket panels and types (classes/tickets/Panels.py, /ticket panel and type, views/tickets/TicketPanel.py,
overhaul item 07-2).

TicketCase, which the other ticket tests use too, has a server of real discord.py objects, so permissions are worked out
as on Discord. Only what goes to Discord is faked. A click goes through discord.py's own view store, filled with nothing
but what main.py registers at boot, as after a restart. Runs against the test database.
"""
import ast
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.components import _component_factory
from discord.ui.view import ViewStore

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.automation import Embeds  # noqa: E402
from classes.automation.common import Refused  # noqa: E402
from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.logging.LogRouter import LogRouter  # noqa: E402
from classes.support.PermissionNotice import PermissionNotice  # noqa: E402
from classes.tickets import Panels, Tickets  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.TicketTransactions import TicketTransactions  # noqa: E402
from modules.Tickets import TicketCommands, _panels, _types  # noqa: E402
from views.tickets.TicketPanel import TicketButton, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUILD, OTHER_GUILD, BOT, OWNER, ADMIN, HELPER, MEMBER, MEMBER_2 = 1801, 1802, 1, 2, 3, 4, 5, 6
HELPERS, ADMINS, BOT_ROLE, MODS, OTHERS = 21, 22, 23, 24, 25
LOBBY, SUPPORT, STAFF_ROOM, NEWS, FORUM, HIDDEN_FORUM = 101, 102, 103, 104, 105, 106
ALL_BOT = {"view_channel", "send_messages", "create_private_threads", "send_messages_in_threads", "manage_threads",
           "read_message_history", "embed_links", "attach_files", "mention_everyone", "manage_messages", "add_reactions"}


def http_error(status: int, kind=discord.HTTPException) :
	return kind(SimpleNamespace(status=status, reason="no"), {"code" : 0, "message" : "no"})


def permissions(*names) -> str :
	return str(discord.Permissions(**{name : True for name in names}).value)


class Click :
	"""An interaction: remembers what was answered, and fails if an answer would be public."""

	def __init__(self, guild, user, **attributes) :
		self.guild, self.user, self.answers, self.done = guild, user, [], False
		self.guild_id = guild.id if guild else None
		self.modal, self.edited, self.views = None, None, []
		self.channel, self.client, self.message = None, None, None
		self.response = SimpleNamespace(is_done=lambda : self.done, defer=AsyncMock(side_effect=self._defer),
		                                edit_message=AsyncMock(side_effect=self._edit),
		                                send_modal=AsyncMock(side_effect=self._modal),
		                                send_message=AsyncMock(side_effect=self._answer))
		self.followup = SimpleNamespace(send=AsyncMock(side_effect=self._answer))
		self.__dict__.update(attributes)

	def _first(self) :
		assert not self.done, "an interaction can be answered once"
		self.done = True

	def _defer(self, *, ephemeral=False, thinking=False) :
		assert ephemeral or not thinking
		self._first()

	def _edit(self, **message) :
		self._first()
		self.edited = message

	def _modal(self, modal) :
		self._first()
		self.modal = modal

	def _answer(self, text, *, ephemeral, allowed_mentions, view=None) :
		assert ephemeral and allowed_mentions.to_dict() == {"parse" : []}
		self.done = True
		self.answers.append(text)
		self.views.append(view)

	@property
	def answer(self) -> str :
		return "\n".join(self.answers)


class Server :
	"""A server of real discord.py objects."""

	def __init__(self) :
		self.state = MagicMock(self_id=BOT, member_cache_flags=discord.MemberCacheFlags.all())
		self.state.store_user = lambda data, **_ : discord.User(state=self.state, data=data)
		self.state.user.id = BOT
		self.state.get_emoji = lambda emoji_id : None
		see = ("view_channel", "read_message_history", "send_messages", "send_messages_in_threads")
		roles = [self.role(GUILD, "@everyone", 0, *see), self.role(HELPERS, "Helpers", 1, *see, mentionable=True),
		         self.role(MODS, "Mods", 2, *see), self.role(OTHERS, "Others", 3, *see),
		         self.role(ADMINS, "Admins", 4, *see, "manage_guild", "manage_channels"),
		         self.role(BOT_ROLE, "Bot", 5, *ALL_BOT)]
		self.member_roles = {BOT : [BOT_ROLE], OWNER : [], ADMIN : [ADMINS], HELPER : [HELPERS], MEMBER : [], MEMBER_2 : []}
		self.guild = discord.Guild(state=self.state, data={"id" : GUILD, "name" : "Bookclub", "owner_id" : OWNER,
		                                                   "member_count" : len(self.member_roles), "roles" : roles})
		for user_id in self.member_roles :
			self.guild._add_member(self.member(user_id))
		staff_only = [self.deny(GUILD, "view_channel"), self.allow(HELPERS, "view_channel"),
		              self.allow(ADMINS, "view_channel"), self.allow(BOT_ROLE, "view_channel")]
		for channel_id, name, kind, overrides in (
				(LOBBY, "lobby", 0, []), (SUPPORT, "support", 0, []), (STAFF_ROOM, "staff", 0, staff_only),
				(NEWS, "news", 5, []), (FORUM, "help", 15, []), (HIDDEN_FORUM, "inside", 15, staff_only)) :
			self.channel(channel_id, name, kind, overrides)

	@staticmethod
	def role(role_id, name, position, *names, mentionable=False) :
		return {"id" : role_id, "name" : name, "position" : position, "color" : 0, "hoist" : False, "managed" : False,
		        "colors" : {"primary_color" : 0, "secondary_color" : None, "tertiary_color" : None}, "flags" : 0,
		        "permissions" : permissions(*names), "mentionable" : mentionable}

	@staticmethod
	def allow(role_id, *names) :
		return {"id" : role_id, "type" : 0, "allow" : permissions(*names), "deny" : "0"}

	@staticmethod
	def deny(role_id, *names) :
		return {"id" : role_id, "type" : 0, "allow" : "0", "deny" : permissions(*names)}

	def channel(self, channel_id, name, kind, overrides, **data) :
		cls = discord.ForumChannel if kind == 15 else discord.TextChannel
		self.guild._add_channel(cls(state=self.state, guild=self.guild, data={
			"id" : channel_id, "name" : name, "type" : kind, "position" : 0, "permission_overwrites" : overrides,
			"available_tags" : [], **data}))

	def override(self, channel_id, *overrides) :
		self.guild.get_channel(channel_id)._fill_overwrites({"permission_overwrites" : list(overrides)})

	def member(self, user_id) -> discord.Member :
		return discord.Member(guild=self.guild, state=self.state, data={
			"user" : {"id" : user_id, "username" : f"user{user_id}", "discriminator" : "0", "avatar" : None},
			"roles" : list(self.member_roles[user_id]), "joined_at" : None, "deaf" : False, "mute" : False, "flags" : 0})


class TicketCase(unittest.IsolatedAsyncioTestCase) :
	"""A server with the Tickets module on, and Discord's messages faked."""

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "Test", 5, None)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)
		Queue().clear()
		self.addCleanup(Queue().clear)
		self.rows = TicketTransactions()
		self.server = Server()
		self.guild = self.server.guild
		self.sent, self.edits, self.deleted = [], [], []
		self.fails = {}  # "send", "edit", "delete" ...: an error, for when Discord refuses
		self.threads, self.created = {}, []  # every thread Discord knows, and how it was asked for
		self.added, self.history = [], {}
		Tickets.reset()

		async def send(channel, content=None, **message) :
			if "send" in self.fails :
				raise self.fails["send"]
			self.sent.append((channel.id, {"content" : content, **message}))
			sent = SimpleNamespace(id=9000 + len(self.sent), jump_url="link")
			sent.delete = AsyncMock(side_effect=lambda : self.deleted.append(sent.id))
			return sent

		async def edit(message, **changes) :
			if "edit" in self.fails :
				raise self.fails["edit"]
			self.edits.append((message.id, changes))

		async def delete(message) :
			if "delete" in self.fails :
				raise self.fails["delete"]
			self.deleted.append(message.id)

		async def create_thread(parent, *, name, content=None, type=None, **options) :
			if "create" in self.fails :
				raise self.fails["create"]
			self.created.append({"name" : name, "type" : type, **options})
			thread = self.thread(7000 + len(self.created), parent, name)
			if not isinstance(parent, discord.ForumChannel) :
				return thread
			message = await send(thread, content, **{key : options[key] for key in ("view", "embed", "allowed_mentions")
			                                         if key in options})
			return SimpleNamespace(thread=thread, message=message)

		async def edit_thread(thread, **changes) :
			if "edit_thread" in self.fails :
				raise self.fails["edit_thread"]
			for name in ("archived", "locked") :
				if name in changes :
					setattr(thread, name, changes[name])
			# discord.py only remembers threads that are open.
			(self.guild._remove_thread if thread.archived else self.guild._add_thread)(thread)

		async def delete_thread(thread, reason=None) :
			self.gone(thread)

		async def add_user(thread, user) :
			self.added.append((thread.id, user.id))

		async def history(thread, limit=None) :
			for message in self.history.get(thread.id, []) :
				yield message

		async def fetch_channel(guild, channel_id) :
			if channel_id not in self.threads :
				raise http_error(404, discord.NotFound)
			return self.threads[channel_id]

		for cls in (discord.TextChannel, discord.ForumChannel) :
			self.patch(patch.object(cls, "create_thread", create_thread))
		for name, fake in (("send", send), ("edit", edit_thread), ("delete", delete_thread), ("add_user", add_user),
		                   ("history", history)) :
			self.patch(patch.object(discord.Thread, name, fake))
		self.patch(patch.object(discord.Guild, "fetch_channel", fetch_channel))
		module = {Modules.get(Modules.TICKETS).key : "ENABLED"}
		self.patch(patch.dict(ConfigData().data, {str(GUILD) : dict(module)}))
		self.patch(patch.object(discord.TextChannel, "send", send))
		self.patch(patch.object(discord.PartialMessage, "edit", edit))
		self.patch(patch.object(discord.PartialMessage, "delete", delete))
		self.notice = self.patch(patch.object(PermissionNotice, "notify", new=AsyncMock()))
		self.log = self.patch(patch.object(LogRouter, "post", return_value=True))

	def patch(self, patcher) :
		started = patcher.start()
		self.addCleanup(patcher.stop)
		return started

	def thread(self, thread_id, parent, name="thread", owner_id=BOT) -> discord.Thread :
		thread = discord.Thread(guild=self.guild, state=self.server.state, data={
			"id" : thread_id, "parent_id" : parent.id, "owner_id" : owner_id, "name" : name,
			"type" : 11 if isinstance(parent, discord.ForumChannel) else 12, "member_count" : 1, "message_count" : 1,
			"thread_metadata" : {"archived" : False, "locked" : False, "auto_archive_duration" : 10080,
			                     "archive_timestamp" : "2026-12-01T00:00:00+00:00"}})
		self.guild._add_thread(thread)
		self.threads[thread_id] = thread
		return thread

	def gone(self, thread) -> None :
		"""Someone deletes a thread on Discord."""
		del self.threads[thread.id]
		self.guild._remove_thread(thread)

	def by(self, user_id=OWNER) -> discord.Member :
		return self.server.member(user_id)

	def role(self, role_id) -> discord.Role :
		return self.guild.get_role(role_id)

	def channel(self, channel_id) :
		return self.guild.get_channel(channel_id)

	def logged(self) -> str :
		return "\n".join(call.args[2].text for call in self.log.call_args_list)

	def panel(self) :
		return Panels.create_panel(self.by(), self.channel(LOBBY), "Hi", None)

	def type(self, name="Help", channel=SUPPORT, role=HELPERS, panel=None, **options) :
		return Panels.add_type(self.by(), panel or self.panel(), name, self.role(role), self.channel(channel),
		                       public=channel == FORUM, **options)

	async def drain(self) :
		while not Queue().empty() :
			await Queue().start()

	async def press(self, view, label, user=MEMBER, drain=True, **attributes) -> Click :
		"""Someone presses a button that the bot posted before a restart."""
		rows = [_component_factory(row) for row in view.to_components()]
		part = next(part for row in rows for part in row.children if part.label == label)
		return await self.dispatch(part.custom_id, rows, user, drain, **attributes)

	async def dispatch(self, custom_id, rows, user=MEMBER, drain=True, data=None, kind=2, **attributes) -> Click :
		message = SimpleNamespace(id=9000, components=rows, interaction_metadata=None, flags=discord.MessageFlags())
		member = self.by(user) if isinstance(user, int) else user
		click = Click(attributes.pop("guild", self.guild), member, message=message, extras={},
		              data={"custom_id" : custom_id, "component_type" : kind, **(data or {})}, **attributes)
		store = ViewStore(self.server.state)  # empty, as after a restart
		store.add_dynamic_items(*self.items())
		store.dispatch_view(kind, custom_id, click)
		for task in list(store._ViewStore__tasks) :
			await task
		if drain :
			await self.drain()
		return click

	@staticmethod
	def items() :
		"""What main.py registers for tickets. It can't be imported in a test (it starts the bot), so its code is read."""
		with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as file :
			hook = next(node for node in ast.walk(ast.parse(file.read()))
			            if isinstance(node, ast.AsyncFunctionDef) and node.name == "setup_hook")
		names = {arg.id for node in ast.walk(hook) if isinstance(node, ast.Call)
		         and ast.unparse(node.func) == "bot.add_dynamic_items" for arg in node.args}
		known = {cls.__name__ : cls for cls in discord.ui.DynamicItem.__subclasses__()}
		return [known[name] for name in names if name in known and known[name].__module__.startswith("views.tickets.")]

	def command(self, cog, name, user=OWNER, channel=None, **attributes) :
		"""Runs a command as this member; returns the interaction."""
		async def run(*args, **kwargs) -> Click :
			click = Click(self.guild, self.by(user), channel=channel or self.channel(LOBBY), **attributes)
			await getattr(cog, name).callback(cog(None), click, *args, **kwargs)
			await self.drain()
			return click

		return run


class TestPanels(TicketCase) :

	def run_command(self, name, user=OWNER) :
		return self.command(TicketCommands, name, user)

	async def test_from_nothing_to_a_posted_panel(self) :
		self.assertIn("Made panel", (await self.run_command("panel_create")()).answer)
		panel, = self.rows.panels(GUILD)
		self.assertIn("Add a ticket type first", (await self.run_command("panel_post")(str(panel.id))).answer)
		for name in ("Help", "Report a member") :
			answer = (await self.run_command("type_add")(str(panel.id), name, self.role(HELPERS), self.channel(SUPPORT))).answer
			self.assertIn(f"Added **{name}**", answer)
		await self.run_command("panel_post")(str(panel.id))
		(channel_id, message), = self.sent
		self.assertEqual(channel_id, LOBBY)
		self.assertEqual(message["content"], "Press a button to contact the staff of **Bookclub**.")
		self.assertEqual(message["allowed_mentions"].to_dict(), {"parse" : []})
		buttons = message["view"].to_components()[0]["components"]
		self.assertEqual([button["label"] for button in buttons], ["Help", "Report a member"])
		self.assertEqual(self.rows.panel(panel.id).message_id, 9001)

	async def test_buttons_work_after_a_restart(self) :
		self.assertIn(TicketButton, self.items())
		kind = self.type()
		view = render(self.guild, self.rows.panel(kind.panel_id), [kind])["view"]
		click = await self.press(view, "Help")
		self.assertIn("Your ticket is open", click.answer)

	async def test_a_button_that_does_nothing_any_more(self) :
		kind = self.type()
		view = render(self.guild, self.rows.panel(kind.panel_id), [kind])["view"]
		with patch.object(Modules, "is_enabled", return_value=False) :
			self.assertIn("module is off", (await self.press(view, "Help")).answer)
		self.rows.update_type(kind.id, server_id=OTHER_GUILD)
		self.assertIn("no longer exists", (await self.press(view, "Help")).answer)
		self.rows.delete_type(kind.id)
		self.assertIn("no longer exists", (await self.press(view, "Help")).answer)

	async def test_changes_reach_the_posted_message(self) :
		kind = self.type()
		self.rows.update_panel(kind.panel_id, message_id=9000)
		await self.run_command("type_edit")("help", name="Questions")
		await self.run_command("panel_edit")(str(kind.panel_id), text="Line\\nnext {member_count}")
		self.assertEqual(self.edits[0][1]["view"].to_components()[0]["components"][0]["label"], "Questions")
		self.assertEqual(self.edits[1][1]["content"], "Line\nnext 6")
		await self.run_command("type_remove")("Questions")
		self.assertIsNone(self.edits[2][1]["view"], "the last button goes too")
		self.fails["edit"] = http_error(404, discord.NotFound)
		answer = (await self.run_command("panel_edit")(str(kind.panel_id), text="x")).answer
		self.assertIn("message is gone", answer)
		self.assertIsNone(self.rows.panel(kind.panel_id).message_id)

	async def test_moving_and_deleting(self) :
		kind = self.type()
		panel_id = str(kind.panel_id)
		await self.run_command("panel_post")(panel_id)
		await self.run_command("panel_post")(panel_id, channel=self.channel(SUPPORT))
		self.assertEqual((self.deleted, self.rows.panel(kind.panel_id).channel_id), ([9001], SUPPORT))
		self.fails["delete"] = http_error(403, discord.Forbidden)
		self.assertIn("delete it yourself", (await self.run_command("panel_delete")(panel_id)).answer)
		self.assertEqual((self.rows.panels(GUILD), self.rows.types(GUILD)), ([], []))

	async def test_a_type_moves_to_another_panel(self) :
		kind, other = self.type(), self.panel()
		for panel_id in (kind.panel_id, other.id) :
			self.rows.update_panel(panel_id, message_id=9000 + panel_id)
		await self.run_command("type_edit")("Help", panel=str(other.id))
		self.assertEqual([message_id - 9000 for message_id, _ in self.edits], [kind.panel_id, other.id])

	async def test_saved_embed(self) :
		embed = Embeds.create(GUILD, "support", {"title" : "Support of {server}"}, OWNER)
		await self.run_command("panel_create")(embed="support")
		panel, = self.rows.panels(GUILD)
		message = render(self.guild, panel, [])
		self.assertEqual((message["embed"].title, message.get("content")), ("Support of Bookclub", None))
		self.assertEqual(Embeds.used_by(GUILD, embed.id), [f"ticket panels: `#{panel.id}`"])
		self.assertIn("no saved embed", (await self.run_command("panel_create")(embed="nope")).answer)

	async def test_overview(self) :
		self.assertIn("has no ticket panels", (await self.run_command("overview")()).answer)
		self.type("Help")
		self.assertNotIn("⚠️", (await self.run_command("overview")()).answer)
		self.guild._remove_role(HELPERS)
		self.assertIn("Can't be opened: Its staff role was deleted", (await self.run_command("overview")()).answer)

	async def test_who_may_set_up(self) :
		self.type()
		for command in TicketCommands(None).app_command.walk_commands() :
			if getattr(getattr(command, "callback", None), "__name__", "").startswith(("panel_", "type_", "overview")) :
				self.assertTrue(command.checks, command.qualified_name)
				click = Click(self.guild, self.by(MEMBER), channel=self.channel(LOBBY))
				self.assertFalse(command.checks[0](click), command.qualified_name)
				click.user = self.by(ADMIN)
				self.assertTrue(command.checks[0](click), command.qualified_name)
		for user_id, count in ((MEMBER, 0), (ADMIN, 1)) :
			click = Click(self.guild, self.by(user_id), channel=self.channel(LOBBY))
			self.assertEqual((len(await _panels(click, "")), len(await _types(click, ""))), (count, count))

	async def test_another_servers_panel(self) :
		panel = self.rows.add_panel(OTHER_GUILD, channel_id=1, text="x")
		self.assertIn("Pick a panel", (await self.run_command("panel_delete")(str(panel.id))).answer)
		self.assertIsNotNone(self.rows.panel(panel.id))
		self.assertIn("Pick a panel", (await self.run_command("panel_delete")("²")).answer)


class TestTypes(TicketCase) :

	def refused(self, *args, **kwargs) -> str :
		with self.assertRaises(Refused) as refused :
			Panels.add_type(self.by(kwargs.pop("user", OWNER)), self.setup, *args, **kwargs)
		return str(refused.exception)

	def setUp(self) :
		super().setUp()
		self.setup = self.panel()

	def test_the_channel_decides_the_mode(self) :
		self.assertEqual((self.type("a").mode, self.type("b", FORUM).mode), ("thread", "forum"))

	def test_public_tickets_have_to_be_meant(self) :
		helpers = self.role(HELPERS)
		self.assertIn("everyone could read", self.refused("Help", helpers, self.channel(FORUM)))
		Panels.add_type(self.by(), self.setup, "Inside", helpers, self.channel(HIDDEN_FORUM))
		text = Panels.notes(self.channel(HIDDEN_FORUM), helpers)
		self.assertIn("not private", text)
		self.assertIn(f"<@&{HELPERS}>", text)
		self.assertNotIn(f"<@&{OTHERS}>", text)
		self.assertIn("everyone on the server can read them", Panels.notes(self.channel(FORUM), helpers))

	def test_private_threads_that_everyone_could_open(self) :
		self.server.override(SUPPORT, self.server.allow(GUILD, "manage_threads"))
		self.assertIn("everyone could read every ticket", self.refused("Help", self.role(HELPERS), self.channel(SUPPORT)))

	def test_staff_hear_who_else_can_open_private_threads(self) :
		support, helpers = self.channel(SUPPORT), self.role(HELPERS)
		self.assertNotIn("Manage Threads", Panels.notes(support, helpers))
		self.server.override(SUPPORT, self.server.allow(MODS, "manage_threads"), self.server.allow(HELPERS, "manage_threads"))
		self.assertIn(f"also goes for: <@&{MODS}>.", Panels.notes(support, helpers))
		self.assertIn("Only members who can see", Panels.notes(self.channel(STAFF_ROOM), helpers))

	def test_what_cant_work(self) :
		helpers, support = self.role(HELPERS), self.channel(SUPPORT)
		self.assertIn("Announcement channels", self.refused("Help", helpers, self.channel(NEWS)))
		self.assertIn("not @\u200beveryone", self.refused("Help", self.guild.default_role, support))
		self.assertIn("**Others** needs **View Channel**", self.refused("Help", self.role(OTHERS), self.channel(STAFF_ROOM)))
		self.server.override(SUPPORT, self.server.deny(BOT_ROLE, "manage_threads", "create_private_threads"))
		self.assertIn("Create Private Threads, Manage Threads", self.refused("Help", helpers, support))
		self.server.override(SUPPORT, self.server.deny(BOT_ROLE, "mention_everyone"))
		self.assertIn("mentioning **Mods**", self.refused("Help", self.role(MODS), support))
		self.assertIsNone(Panels.problem(support, helpers, "Help"), "Helpers can be mentioned by anyone")

	def test_a_forum_that_requires_tags(self) :
		self.server.channel(200, "tagged", 15, [], flags=1 << 4)
		forum = self.channel(200)
		self.assertIn("requires a tag", self.refused("Help", self.role(HELPERS), forum, public=True))
		forum._available_tags = {1 : discord.ForumTag(name="help")}
		self.assertIsNone(Panels.problem(forum, self.role(HELPERS), "Help"))

	def test_only_where_the_staff_member_can_come(self) :
		self.server.override(SUPPORT, self.server.deny(ADMINS, "view_channel"))
		self.assertIn("You can't set up tickets in", self.refused("Help", self.role(HELPERS), self.channel(SUPPORT), user=ADMIN))

	def test_names_are_unique(self) :
		self.type("Help")
		self.assertIn("already is", self.refused("  hELP ", self.role(HELPERS), self.channel(SUPPORT)))
		self.assertIsNone(self.rows.add_type(GUILD, name="Help", staff_role_id=1, mode="thread", parent_id=1))

	async def test_limits(self) :
		for number in range(Panels.MAX_BUTTONS) :
			self.type(str(number), panel=self.setup)
		self.assertIn("25 ticket types", self.refused("Help", self.role(HELPERS), self.channel(SUPPORT)))
		view = render(self.guild, self.setup, self.rows.types(GUILD, self.setup.id))["view"]
		self.assertEqual(len(view.children), 25)

	def test_edit_keeps_the_rest(self) :
		kind = self.type(emoji="🎫")
		changed = Panels.edit_type(self.by(), kind, emoji="none")
		self.assertEqual((changed.name, changed.emoji, changed.parent_id), ("Help", None, SUPPORT))
		with self.assertRaisesRegex(Refused, "everyone could read") :
			Panels.edit_type(self.by(), kind, parent=self.channel(FORUM))
		self.assertEqual(Panels.edit_type(self.by(), kind, parent=self.channel(FORUM), public=True).mode, "forum")
		self.guild._remove_channel(self.channel(FORUM))
		with self.assertRaisesRegex(Refused, "was deleted") :
			Panels.edit_type(self.by(), self.rows.type(kind.id), role=self.role(MODS))
		with self.assertRaisesRegex(Refused, "isn't an emoji") :
			Panels.edit_type(self.by(), kind, emoji="abc")
		with self.assertRaisesRegex(Refused, "something to change") :
			Panels.edit_type(self.by(), kind)

	async def test_form(self) :
		self.type()
		click = await self.command(TicketCommands, "type_form")("Help")
		for field, text in zip(click.modal.fields, ("What happened?", " ", "Proof (Optional)", "", "")) :
			field._value = text
		saved = Click(self.guild, self.by())
		await click.modal.on_submit(saved)
		self.assertIn("asks 2 question(s)", saved.answer)
		self.assertEqual(self.rows.type_by_name(GUILD, "help").questions, [("What happened?", True), ("Proof", False)])
		again = (await self.command(TicketCommands, "type_form")("Help")).modal
		self.assertEqual([field.default for field in again.fields], ["What happened?", "Proof (optional)", None, None, None])

	async def test_opening_message(self) :
		kind = self.type()
		click = await self.command(TicketCommands, "type_message")("Help")
		click.modal.text._value = "Hi {user}"
		await click.modal.on_submit(Click(self.guild, self.by()))
		self.assertEqual(self.rows.type(kind.id).opening_message, "Hi {user}")
		click.modal.text._value = "x" * (Panels.MAX_OPENING + 1)
		refused = Click(self.guild, self.by())
		await click.modal.on_submit(refused)
		self.assertIn("at most", refused.answer)

	def test_setting_changes_are_logged(self) :
		self.type("Help @everyone")
		self.assertIn("added the ticket type **Help @\u200beveryone**", self.logged())


if __name__ == "__main__" :
	unittest.main()
