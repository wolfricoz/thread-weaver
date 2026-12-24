"""Tests for who may change which permissions (classes/permissions/Access.py, the confirm step, overhaul item 14-7).

Only Administrators and staff groups with the scope can use /permissions; nobody can hand out a permission they don't
have in that channel; only the person who ran a command can confirm it, and everything is checked again then.
CommandTestCase is the base for the other /permissions tests: a server of real discord.py objects, the real database
and queue, and a stand-in for the interaction.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database

# Importing the cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.AccessControl import AccessControl  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.StaffScopes import CHANGE_PERMISSIONS, has_scope  # noqa: E402
from classes.permissions import Access, Writer  # noqa: E402
from classes.permissions.Overrides import Override, ROLE, Target, bits  # noqa: E402
from classes.permissions.Writer import PermissionWriter, change  # noqa: E402
from database.exceptions.CommitError import CommitError  # noqa: E402
from database.transactions.StaffScopeTransactions import StaffScopeTransactions  # noqa: E402
from modules.Permissions import PermissionCommands  # noqa: E402
from tests.test_modules import test_permission_writer as writer_tests  # noqa: E402
from tests.test_modules.test_permission_writer import (ADMINS, BASE, BOT_ROLE, CATEGORY, EVERYONE, FORUM, GENERAL,  # noqa: E402
                                                       GUILD, MEMBERS, SEND, STAFF, SYNCED, VIEW, VOICE)
from views.permissions.ConfirmChange import ConfirmChange  # noqa: E402

ADMIN, OWNER, MOD, OTHER = 3, 999, 4, 5
MOD_ROLE = 20
SPEAK = bits("speak")
READ_ONLY = Override(deny=SEND)


class Interaction :
	"""Just enough of discord.Interaction: remembers what was answered, and whether that was private."""

	def __init__(self, guild, user, channel) :
		self.guild, self.user, self.channel, self.guild_id = guild, user, channel, guild.id
		self.data, self.replies, self.edits, self.views = {}, [], [], []
		self.done = False
		self.response = SimpleNamespace(
			is_done=lambda : self.done, defer=AsyncMock(side_effect=self._defer), send_modal=AsyncMock(),
			send_message=AsyncMock(side_effect=self._send), edit_message=AsyncMock(side_effect=self._edit))
		self.followup = SimpleNamespace(send=AsyncMock(side_effect=self._follow))
		self.edit_original_response = AsyncMock(side_effect=self._edit)

	async def _defer(self, **_) :
		self.done = True

	async def _send(self, content=None, **kwargs) :
		assert not self.done, "Discord takes one first answer"
		self.done = True
		await self._follow(content, **kwargs)

	async def _follow(self, content=None, *, ephemeral=False, embed=None, view=None, **_) :
		assert ephemeral, "permission answers are private"
		self.replies.append(embed.description if embed else content)
		if view :
			self.views.append(view)

	async def _edit(self, content=None, **kwargs) :
		self.done = True
		self.edits.append(content)

	@property
	def confirm(self) -> ConfirmChange | None :
		return next((view for view in reversed(self.views) if isinstance(view, ConfirmChange)), None)


class CommandTestCase(writer_tests.WriterTestCase) :
	"""The writer's test server with the Safety module on, and members with different powers."""

	def setUp(self) :
		super().setUp()
		self.use(BASE | bits("speak", "stream", "add_reactions", "create_public_threads", "create_private_threads",
		                     "send_messages_in_threads", "manage_webhooks"))
		StaffScopes.clear_cache()
		Writer._running.clear()
		self.config = {Modules.get(Modules.SAFETY).key : "ENABLED"}
		for p in (patch.dict(ConfigData().data, {str(GUILD) : self.config}),
		          patch.object(AccessControl(), "premium", [])) :
			p.start()
			self.addCleanup(p.stop)
		self.addCleanup(StaffScopes.clear_cache)
		self.cog = PermissionCommands(MagicMock())

	def use(self, bot_permissions) :
		"""A fresh server where the bot has these permissions."""
		self.server = writer_tests.Server(bot_permissions)
		self.guild = self.server.guild
		self.guild._add_role(discord.Role(guild=self.guild, state=self.server.state,
		                                  data=self.server.role(MOD_ROLE, "Mods", 4, bits("manage_messages"))))
		self.server.add_member(ADMIN, [ADMINS])
		self.server.add_member(OWNER, [])
		self.server.add_member(MOD, [MOD_ROLE])
		self.server.add_member(OTHER, [MEMBERS])

	def member(self, user_id) -> discord.Member :
		return self.guild.get_member(user_id)

	def staff_group(self, scopes=CHANGE_PERMISSIONS, channels=None) :
		"""Gives the Mods role a staff group."""
		StaffScopeTransactions().set_role(GUILD, MOD_ROLE, StaffScopes.MODERATOR, scopes, channels)
		StaffScopes.clear_cache()

	def interaction(self, user_id=ADMIN, channel=GENERAL) -> Interaction :
		return Interaction(self.guild, self.member(user_id), self.server.channel(channel))

	def command(self, name) :
		return next(c for c in self.cog.walk_app_commands() if c.qualified_name == f"permissions {name}")

	async def run_command(self, name, *args, user_id=ADMIN, **kwargs) -> Interaction :
		"""Runs a command the way discord.py does: its checks first. Channels are given by id."""
		interaction = self.interaction(user_id)
		command = self.command(name)
		self.assertTrue(await command._check_can_run(interaction), f"{user_id} may not run {name}")
		args = [self.server.channel(arg) if isinstance(arg, int) else arg for arg in args]
		await command.callback(self.cog, interaction, *args, **kwargs)
		return interaction

	async def press(self, view, button, user_id=ADMIN) -> Interaction :
		"""Clicks a button by its label, through discord.py's own checks, and runs the queue meanwhile."""
		item = next(i for i in view.walk_children() if getattr(i, "label", None) == button)
		interaction = self.interaction(user_id)
		task = self.loop_task(view._scheduled_task(item, interaction))
		while not task.done() or not Writer.Queue().empty() :
			await Writer.Queue().start()
			await writer_tests.asyncio.sleep(0)
		await task
		return interaction

	@staticmethod
	def loop_task(coroutine) :
		return writer_tests.asyncio.get_running_loop().create_task(coroutine)

	async def confirmed(self, interaction, user_id=ADMIN) -> str :
		"""Confirms the preview and returns the last text shown."""
		self.assertIsNotNone(interaction.confirm, interaction.replies)
		return (await self.press(interaction.confirm, "Confirm", user_id)).edits[-1]


class TestWhoMayUseIt(CommandTestCase) :

	async def allowed(self, user_id) -> bool :
		results = set()
		for command in self.cog.walk_app_commands() :
			if not isinstance(command, discord.app_commands.Group) :
				results.add(await command._check_can_run(self.interaction(user_id)))
		self.assertEqual(len(results), 1, "every command has the same rule")
		return results.pop()

	async def test_without_staff_groups_only_administrators(self) :
		self.assertEqual([await self.allowed(i) for i in (ADMIN, OWNER, MOD, OTHER)], [True, True, False, False])

	async def test_administrators_keep_it_next_to_staff_groups(self) :
		self.staff_group(scopes="forum.staff")
		self.assertEqual([await self.allowed(i) for i in (ADMIN, OWNER, MOD, OTHER)], [True, True, False, False])
		self.staff_group()
		self.assertEqual([await self.allowed(i) for i in (ADMIN, OWNER, MOD, OTHER)], [True, True, True, False])

	async def test_other_scopes_still_follow_the_groups_alone(self) :
		self.assertEqual([s.name for s in StaffScopes.SCOPES.values() if s.administrators],
		                 [CHANGE_PERMISSIONS, StaffScopes.RESTORE_CHANNELS])
		self.staff_group()
		self.assertFalse(has_scope(self.member(ADMIN), StaffScopes.FORUM_STAFF, self.server.channel(GENERAL)))

	async def test_no_group_has_it_by_default(self) :
		self.assertEqual(StaffScopes.get(CHANGE_PERMISSIONS).presets, StaffScopes.NOBODY)

	async def test_a_group_works_only_in_its_channels(self) :
		self.staff_group(channels=f"{GENERAL}")
		self.assertTrue(await self.allowed(MOD))
		interaction = await self.run_command("template apply", "read-only", VOICE, user_id=MOD)
		self.assertIn(f"can't change permissions in <#{VOICE}>", interaction.replies[0])
		self.assertIsNone(interaction.confirm)
		interaction = await self.run_command("copy", VOICE, GENERAL, user_id=MOD)
		self.assertIn(f"<#{VOICE}>", interaction.replies[0], "the source counts too")

	async def test_channels_that_follow_a_category_count(self) :
		self.staff_group(channels=f"{GENERAL},{CATEGORY}")
		writer = self.writer(CATEGORY)
		self.assertIsNone(Access.refusal(self.member(MOD), writer), "a category covers its channels")
		with patch.object(Access, "has_scope", lambda member, scope, channel : channel.id != SYNCED) :
			self.assertIn(f"<#{SYNCED}>", Access.refusal(self.member(MOD), writer))

	async def test_the_module_is_off(self) :
		self.config[Modules.get(Modules.SAFETY).key] = "DISABLED"
		with self.assertRaises(Modules.ModuleDisabled) :
			await self.command("template list")._check_can_run(self.interaction())
		self.assertFalse(Access.may_use(self.interaction()))


class TestHandingOut(CommandTestCase) :

	def setUp(self) :
		super().setUp()
		self.staff_group()

	def refusal(self, before, after, user_id=MOD, target=Target(ROLE, MEMBERS), channel=GENERAL) :
		self.server.set(channel, before)
		writer = PermissionWriter(self.guild, [change(self.server.channel(channel), target, after)], Writer.SET, user_id, "x")
		return Access.refusal(self.member(user_id), writer)

	async def test_only_what_you_have_yourself(self) :
		webhooks = bits("manage_webhooks")
		self.assertIn("Manage Webhooks", self.refusal({}, Override(allow=webhooks)))
		self.assertIsNone(self.refusal({}, Override(allow=webhooks), user_id=ADMIN))
		self.assertIsNone(self.refusal({}, Override(allow=webhooks), user_id=OWNER))
		self.assertIsNone(self.refusal({}, Override(allow=SEND)))
		self.assertIsNone(self.refusal({}, Override(deny=webhooks)), "taking away isn't handing out")

	async def test_it_counts_per_channel(self) :
		mods = Target(ROLE, MOD_ROLE)
		self.assertIn("Send Messages", self.refusal({EVERYONE : READ_ONLY}, Override(allow=SEND)))
		self.assertIsNone(self.refusal({mods : Override(allow=bits("manage_webhooks"))},
		                               Override(allow=bits("manage_webhooks"))))

	async def test_lifting_a_deny_is_handing_out(self) :
		denied = {EVERYONE : READ_ONLY}
		self.assertIn("Send Messages", self.refusal(denied, Override(), target=EVERYONE))
		self.assertIsNone(self.refusal(denied, Override(), target=EVERYONE, user_id=ADMIN))

	async def test_a_channel_you_cant_see(self) :
		hidden = {EVERYONE : Override(deny=VIEW)}
		self.assertIn("View Channel", self.refusal(hidden, Override(allow=VIEW), target=Target(ROLE, MOD_ROLE)))
		self.assertIn("Send Messages", self.refusal(hidden, Override(allow=SEND)), "nothing counts there")

	async def test_permissions_that_were_there_already_dont_count(self) :
		webhooks = bits("manage_webhooks")
		self.assertIsNone(self.refusal({Target(ROLE, MEMBERS) : Override(allow=webhooks)},
		                               Override(allow=webhooks, deny=SEND)))

	async def test_what_the_bot_keeps_doesnt_count(self) :
		bot = Target.of(self.guild.me)
		silenced = {EVERYONE : READ_ONLY, Target(ROLE, BOT_ROLE) : Override(allow=SEND)}
		self.assertIsNone(self.refusal(silenced, Override(allow=SEND), target=bot))
		self.assertIn("Send Messages", self.refusal({EVERYONE : READ_ONLY}, Override(allow=SEND), target=bot))

	async def test_every_command_checks_it(self) :
		"""Copy, templates and undo; /permissions set is in test_permission_massset.py."""
		self.server.set(GENERAL, {Target(ROLE, MEMBERS) : Override(allow=bits("manage_webhooks"))})
		interaction = await self.run_command("copy", GENERAL, FORUM, user_id=MOD)
		self.assertIn("can't hand out", interaction.replies[0])
		self.assertIsNone(interaction.confirm)
		await self.confirmed(await self.run_command("copy", FORUM, GENERAL, replace=True))
		self.assertEqual(self.server.get(GENERAL), {})
		interaction = await self.run_command("undo", user_id=MOD)
		self.assertIn("can't hand out", interaction.replies[0])
		self.server.set(GENERAL, {EVERYONE : Override(deny=VIEW)})
		interaction = await self.run_command("template apply", "staff-only", GENERAL, user_id=MOD)
		self.assertIn("View Channel", interaction.replies[0])
		self.assertIsNone(interaction.confirm)

	async def test_long_refusals_fit(self) :
		channels = self.server.many(30)
		every = Override(allow=discord.Permissions.all_channel().value)
		writer = PermissionWriter(self.guild, [change(c, Target(ROLE, MEMBERS), every) for c in channels], Writer.SET, MOD, "x")
		text = Access.refusal(self.member(MOD), writer)
		self.assertIn("25 more channels", text)
		interaction = self.interaction(MOD)
		from views.permissions.ConfirmChange import propose
		await propose(interaction, writer)
		self.assertLessEqual(len(interaction.replies[0]), 2000)


class TestConfirm(CommandTestCase) :

	async def ask(self, user_id=ADMIN) -> Interaction :
		return await self.run_command("template apply", "read-only", GENERAL, user_id=user_id)

	async def test_nothing_happens_before_the_confirm(self) :
		interaction = await self.ask()
		interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
		self.assertIn("everyone: deny Add Reactions, Send Messages", interaction.replies[0])
		self.assertEqual((self.server.order, self.rows()), ([], 0))
		self.assertIn("1 of 1 channel changed", await self.confirmed(interaction))
		self.assertEqual(self.server.order, [GENERAL])

	async def test_only_the_person_who_ran_it(self) :
		interaction = await self.ask()
		for user_id in (OWNER, MOD) :
			answer = await self.press(interaction.confirm, "Confirm", user_id)
			self.assertIn("Only the person", answer.replies[0])
		self.assertFalse(interaction.confirm.is_finished())
		self.assertEqual(self.server.order, [])

	async def test_cancel(self) :
		interaction = await self.ask()
		answer = await self.press(interaction.confirm, "Cancel")
		self.assertIn("Nothing was changed", answer.edits[0])
		self.assertEqual((self.server.order, interaction.confirm.is_finished()), ([], True))

	async def test_a_double_click_changes_it_once(self) :
		interaction = await self.ask()
		await self.confirmed(interaction)
		await self.press(interaction.confirm, "Confirm")
		self.assertEqual((self.server.order, self.rows()), ([GENERAL], 1))

	async def test_someone_who_lost_the_scope(self) :
		self.staff_group()
		interaction = await self.ask(MOD)
		self.staff_group(scopes="forum.staff")
		answer = await self.press(interaction.confirm, "Confirm", MOD)
		self.assertIn("no longer", answer.replies[0])
		self.assertEqual(self.server.order, [])

	async def test_the_module_was_switched_off(self) :
		interaction = await self.ask()
		self.config[Modules.get(Modules.SAFETY).key] = "DISABLED"
		await self.press(interaction.confirm, "Confirm")
		self.assertEqual(self.server.order, [])

	async def test_someone_who_lost_the_permission_they_hand_out(self) :
		self.staff_group()
		mods = Target(ROLE, MOD_ROLE)
		webhooks = Override(allow=bits("manage_webhooks"))
		self.server.set(GENERAL, {mods : webhooks})
		self.server.set(FORUM, {mods : webhooks})
		interaction = await self.run_command("copy", GENERAL, FORUM, VOICE, user_id=MOD)
		self.assertIn("can't hand out", interaction.replies[0], "not in the voice channel")
		self.server.set(GENERAL, {mods : webhooks, Target(ROLE, MEMBERS) : webhooks})
		interaction = await self.run_command("copy", GENERAL, FORUM, user_id=MOD)
		self.server.set(FORUM, {})
		self.assertIn("can't hand out", await self.confirmed(interaction, MOD))
		self.assertEqual(self.server.order, [])

	async def test_changed_since_the_preview(self) :
		interaction = await self.ask()
		self.server.set(GENERAL, {EVERYONE : Override(allow=SEND)})
		answer = await self.press(interaction.confirm, "Confirm")
		self.assertEqual(answer.edits[-1], "Nothing was changed.")
		self.assertIn("since the preview", answer.replies[0])
		self.assertEqual(self.server.order, [])

	async def test_the_state_before_cant_be_saved(self) :
		interaction = await self.ask()
		with patch.object(Writer.Snapshots, "take", side_effect=CommitError()) :
			self.assertIn("couldn't be saved", await self.confirmed(interaction))
		self.assertEqual(self.server.order, [])

	async def test_an_error_is_told(self) :
		interaction = await self.ask()
		with patch.object(Writer.Snapshots, "take", side_effect=RuntimeError("x")), self.assertLogs(level="ERROR") :
			answer = await self.press(interaction.confirm, "Confirm")
		self.assertIn("went wrong", answer.replies[0])

	async def test_the_bot_misses_a_permission(self) :
		self.use(BASE)  # no Add Reactions
		with patch.object(Writer.PermissionNotice, "respond", AsyncMock()) as respond :
			interaction = await self.ask()
		self.assertIn("add_reactions", respond.await_args.kwargs["missing"])
		self.assertIsNone(interaction.confirm)

	async def test_nothing_to_change_has_no_buttons(self) :
		await self.confirmed(await self.ask())
		interaction = await self.ask()
		self.assertIn("Nothing would change", interaction.replies[0])
		self.assertIsNone(interaction.confirm)


if __name__ == "__main__" :
	unittest.main()
