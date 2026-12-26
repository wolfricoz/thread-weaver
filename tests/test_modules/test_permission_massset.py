"""Tests for setting permissions on many channels (classes/permissions/MassSet.py, /permissions set, item 14-4).

Every way to pick channels finds the right ones, the change applies as previewed, and it's for premium servers only.
"""
import unittest

import discord

from tests.test_modules import test_permission_access as base
from classes.automation.Triggers import MatchType, Trigger
from classes.kernel.AccessControl import AccessControl
from classes.permissions import MassSet
from classes.permissions.MassSet import ChannelPick, States
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits
from tests.test_modules.test_permission_access import (ADMIN, CATEGORY, FORUM, GENERAL, GUILD, MEMBERS, MOD, OWNER, SEND,
                                                       STAFF as PERSON, SYNCED, VIEW, VOICE)
from views.permissions.MassSetLayout import MassSetLayout, NameModal
from views.permissions.PermissionPanel import MENUS

ALL, SOME, ONE = Target(ROLE, GUILD), Target(ROLE, MEMBERS), Target(MEMBER, PERSON)


class TestPicking(base.CommandTestCase) :

	def setUp(self) :
		super().setUp()
		self.server.add(discord.StageChannel, 105, "event-stage", 13, parent=CATEGORY)
		self.server.add(discord.TextChannel, 106, "Event-chat", 5)
		self.server.add(discord.CategoryChannel, 107, "event rooms", 4)

	def found(self, *channels, types=(), name=None) -> set[int] :
		pick = ChannelPick(set(channels), set(types), Trigger(MatchType.REGEX, name) if name else None)
		found = [channel.id for channel in pick.find(self.guild)]
		self.assertEqual(len(found), len(set(found)))
		return set(found)

	async def test_nothing_picked_is_no_channels(self) :
		self.assertEqual(self.found(), set())

	async def test_a_list(self) :
		self.assertEqual(self.found(GENERAL, VOICE), {GENERAL, VOICE})
		self.assertEqual(self.found(GENERAL, 999), {GENERAL}, "one is deleted")
		self.assertEqual(self.found(999), set())

	async def test_a_category(self) :
		self.assertEqual(self.found(CATEGORY), {CATEGORY, SYNCED, 105})
		self.assertEqual(self.found(CATEGORY, SYNCED, GENERAL), {CATEGORY, SYNCED, 105, GENERAL})

	async def test_types(self) :
		self.assertEqual(self.found(types=["text"]), {SYNCED, GENERAL, 106})
		self.assertEqual(self.found(types=["voice", "stage"]), {VOICE, 105})
		self.assertEqual(self.found(types=["forum"]), {FORUM})
		self.assertEqual(self.found(types=["category"]), {CATEGORY, 107})
		self.assertEqual(self.found(types=list(MassSet.TYPES)), {channel.id for channel in self.guild.channels})

	async def test_a_name_pattern(self) :
		self.assertEqual(self.found(name="^event"), {105, 106}, "a category would take its synced channels along")
		self.assertEqual(self.found(name="^event", types=["category"]), {107})

	async def test_together_they_narrow_down(self) :
		self.assertEqual(self.found(CATEGORY, types=["text"]), {SYNCED})
		self.assertEqual(self.found(CATEGORY, name="^event"), {105})
		self.assertEqual(self.found(CATEGORY, types=["text"], name="^event"), set())


class TestSetting(base.CommandTestCase) :

	async def test_allow_deny_and_neutral(self) :
		states = States()
		states.set("allow", SEND | VIEW)
		states.set("deny", VIEW)
		states.set("neutral", bits("connect"))
		self.assertEqual(states, States(SEND, VIEW, bits("connect")))
		self.server.set(GENERAL, {SOME : Override(allow=bits("connect") | VIEW, deny=bits("add_reactions"))})
		item, other = MassSet.changes([self.server.channel(GENERAL)], [SOME, ONE], states)
		self.assertEqual(item.after, Override(SEND, VIEW | bits("add_reactions")))
		self.assertEqual(other.after, Override(SEND, VIEW))
		states.set(None, SEND | VIEW | bits("connect"))
		self.assertFalse(states)


class TestPanel(base.CommandTestCase) :

	def setUp(self) :
		super().setUp()
		AccessControl().premium.append(GUILD)

	async def open(self, user_id=ADMIN) -> MassSetLayout :
		return (await self.run_command("set", user_id=user_id)).views[0]

	async def filled(self, state="Deny", names=("send_messages",), user_id=ADMIN) -> MassSetLayout :
		"""A panel set to change these permissions for everyone and one member, in two channels."""
		panel = await self.open(user_id)
		await panel.pick_channels(self.interaction(user_id), [discord.Object(GENERAL), discord.Object(VOICE)])
		await panel.pick_who(self.interaction(user_id), [self.member(PERSON)])
		await self.press(panel, "Add everyone", user_id)
		for menu, all_names in MENUS.items() :
			panel.picked[menu] = {name for name in names if name in all_names}
		await self.press(panel, state, user_id)
		return panel

	async def test_applies_as_previewed(self) :
		panel = await self.filled()
		interaction = await self.press(panel, "Preview")
		self.assertIn("**4 overrides** in **2 channels**", interaction.replies[0])
		self.assertEqual(self.server.order, [])
		text = await self.confirmed(interaction)
		self.assertEqual(text, "Set permissions for everyone, user2 (deny Send Messages): 2 of 2 channels changed.")
		for channel in (GENERAL, VOICE) :
			self.assertEqual(self.server.get(channel), {ALL : Override(deny=SEND), ONE : Override(deny=SEND)})
		self.assertEqual(self.server.get(FORUM), {})
		await self.confirmed(await self.run_command("undo"))
		self.assertEqual((self.server.get(GENERAL), self.server.get(VOICE)), ({}, {}))

	async def test_free_servers(self) :
		AccessControl().premium.clear()
		interaction = await self.run_command("set")
		self.assertIn("premium feature", interaction.replies[0])
		self.assertEqual(interaction.views, [])

	async def test_premium_ending_meanwhile(self) :
		panel = await self.filled()
		interaction = await self.press(panel, "Preview")
		AccessControl().premium.clear()
		self.assertIn("premium feature", await self.confirmed(interaction))
		self.assertIn("premium feature", (await self.press(panel, "Preview")).replies[0])
		self.assertEqual(self.server.order, [])

	async def test_nobody_hands_out_more_than_they_have(self) :
		self.staff_group()
		panel = await self.filled("Allow", ("manage_webhooks",), MOD)
		interaction = await self.press(panel, "Preview", MOD)
		self.assertIn("can't hand out", interaction.replies[0])
		self.assertIsNone(interaction.confirm)
		panel = await self.filled("Allow", ("send_messages",), MOD)
		self.assertIsNotNone((await self.press(panel, "Preview", MOD)).confirm)

	async def test_only_the_person_who_opened_it(self) :
		panel = await self.filled()
		self.assertIn("Only the person", (await self.press(panel, "Preview", OWNER)).replies[0])

	async def test_says_what_is_missing(self) :
		panel = await self.open()
		self.assertIn("No channels", (await self.press(panel, "Preview")).replies[0])
		await panel.pick_types(self.interaction(), ["voice"])
		self.assertIn("who it's for", (await self.press(panel, "Preview")).replies[0])
		await self.press(panel, "Add everyone")
		self.assertIn("Pick permissions", (await self.press(panel, "Preview")).replies[0])
		await self.press(panel, "Remove everyone")
		self.assertEqual(panel.targets, [])

	async def test_the_name_pattern(self) :
		panel = await self.open()
		await self.press(panel, "Name pattern…")
		modal = NameModal(panel)
		modal.field._value = "^gene"
		await modal.on_submit(self.interaction())
		self.assertEqual([channel.id for channel in panel.pick.find(self.guild)], [GENERAL])
		interaction = self.interaction()
		await panel.set_name(interaction, "(?=look)")
		self.assertIn("doesn't work", interaction.replies[0])
		await panel.set_name(self.interaction(), "")
		self.assertEqual(panel.pick.find(self.guild), [])

	async def test_a_menu_through_discord_py(self) :
		"""The values Discord sends reach the panel."""
		panel = await self.open()
		menu = next(i for i in panel.walk_children() if getattr(i, "placeholder", None) == "Only these types")
		interaction = self.interaction()
		interaction.data = {"values" : ["forum"], "component_type" : 3}
		await panel._scheduled_task(menu, interaction)
		self.assertEqual(panel.pick.types, {"forum"})

	async def test_clear_and_close(self) :
		panel = await self.filled()
		await self.press(panel, "Clear permissions")
		self.assertFalse(panel.states)
		await self.press(panel, "Close")
		self.assertTrue(panel.is_finished())

	async def test_fits_discords_limits(self) :
		channels = self.server.many(60)
		panel = await self.filled("Allow", [name for menu in MENUS.values() for name in menu])
		panel.pick.channel_ids = {channel.id for channel in channels[:25]}
		panel.targets = [Target(MEMBER, 10 ** 18 + i) for i in range(25)] + [ALL]
		panel.pick.name = Trigger(MatchType.REGEX, "`room`" * 16)
		panel.render()
		self.assertTrue(panel.to_components())
		self.assertLess(panel.content_length(), 4000)
		self.assertLessEqual(panel.total_children_count, 40)
		panel.pick.name = None
		writer = panel.writer(ADMIN)
		self.assertLess(len(writer.summary), 600)
		interaction = self.interaction()
		from views.permissions.ConfirmChange import propose
		self.use(bits("administrator"))
		writer.guild = self.guild
		with base.patch.object(base.PermissionWriter, "problems", return_value=[]) :
			await propose(interaction, writer)
		self.assertLessEqual(len(interaction.replies[0]), 4096)


if __name__ == "__main__" :
	unittest.main()
