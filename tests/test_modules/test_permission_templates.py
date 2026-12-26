"""Tests for permission templates (classes/permissions/Templates.py, /permissions template, overhaul item 14-2).

The built-in templates do what they say for everyone, keep the bot in, and can be undone; a server's own templates are
saved, edited, applied and deleted, and can't be used to get more permissions than you have.
"""
import unittest
from unittest.mock import patch

import discord

from tests.test_modules import test_permission_access as base
from classes.kernel import StaffScopes
from classes.logging import entries
from classes.permissions import Overrides, Templates
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits
from classes.permissions.Templates import EVERYONE, Entry, ONE_ROLE, STAFF, TemplateError
from database.transactions.ServerTransactions import ServerTransactions
from tests.test_modules.test_permission_access import (ADMIN, BASE, BOT_ROLE, CATEGORY, FORUM, GENERAL, GUILD, MEMBERS,
                                                       MOD, MOD_ROLE, OTHER, SEND, STAFF as PERSON, SYNCED, VIEW, VOICE)
from views.permissions import TemplateLayout as layout_module
from views.permissions.PermissionPanel import MENUS
from views.permissions.TemplateLayout import TemplateLayout

ALL, MODS, SOME = Target(ROLE, GUILD), Target(ROLE, MOD_ROLE), Target(ROLE, MEMBERS)


class TestBuiltIn(base.CommandTestCase) :

	async def apply(self, name, *channels, **options) :
		interaction = await self.run_command("template apply", name, *channels, **options)
		return await self.confirmed(interaction)

	def can(self, user_id, permission, channel=GENERAL) -> bool :
		"""discord.py's own answer."""
		return getattr(self.server.channel(channel).permissions_for(self.member(user_id)), permission)

	async def test_read_only(self) :
		self.staff_group()
		self.server.set(GENERAL, {SOME : Override(allow=SEND | VIEW), MODS : Override(allow=SEND),
		                          Target(MEMBER, PERSON) : Override(allow=SEND)})
		await self.apply("read-only", GENERAL)
		for user_id in (OTHER, PERSON) :
			for name in ("send_messages", "send_messages_in_threads", "create_public_threads", "add_reactions") :
				self.assertFalse(self.can(user_id, name), name)
			self.assertTrue(self.can(user_id, "view_channel"))
		self.assertTrue(self.can(MOD, "send_messages"), "staff keep what they had")
		self.assertTrue(self.can(base.writer_tests.BOT, "send_messages"))
		self.assertEqual(self.server.get(GENERAL)[SOME], Override(allow=VIEW), "the rest of the override stays")

	async def test_read_only_voice_is_silent(self) :
		await self.apply("read-only", VOICE)
		self.assertFalse(self.can(OTHER, "speak", VOICE))
		self.assertTrue(self.can(OTHER, "connect", VOICE))
		await self.apply("read-only", GENERAL)
		self.assertFalse(self.server.get(GENERAL)[ALL].deny & base.SPEAK, "nothing extra on text channels")

	async def test_the_bot_isnt_given_what_it_didnt_have(self) :
		self.server.set(GENERAL, {Target(ROLE, BOT_ROLE) : Override(deny=SEND)})
		await self.apply("read-only", GENERAL)
		self.assertFalse(self.can(base.writer_tests.BOT, "send_messages"))

	async def test_hidden_keeps_the_bot_in(self) :
		self.staff_group()
		self.server.set(GENERAL, {SOME : Override(allow=VIEW), MODS : Override(allow=VIEW),
		                          Target(ROLE, BOT_ROLE) : Override(allow=VIEW)})
		self.assertIn("1 of 1 channel changed", await self.apply("hidden", GENERAL))
		self.assertEqual([self.can(i, "view_channel") for i in (OTHER, MOD, ADMIN)], [False, False, True])
		for name in ("view_channel", "manage_channels", "manage_roles") :
			self.assertTrue(self.can(base.writer_tests.BOT, name), name)

	async def test_staff_only(self) :
		self.staff_group()
		self.server.set(GENERAL, {SOME : Override(allow=VIEW), MODS : Override(deny=VIEW)})
		await self.apply("staff-only", GENERAL)
		self.assertEqual([self.can(i, "view_channel") for i in (OTHER, MOD, base.writer_tests.BOT)], [False, True, True])

	async def test_staff_only_needs_staff_roles(self) :
		interaction = await self.run_command("template apply", "staff-only", GENERAL)
		self.assertIn("/staff group add", interaction.replies[0])
		StaffScopes.StaffScopeTransactions().set_role(GUILD, 777, StaffScopes.MODERATOR, "", None)  # a deleted role
		StaffScopes.clear_cache()
		interaction = await self.run_command("template apply", "staff-only", GENERAL)
		self.assertIsNone(interaction.confirm)

	async def test_undo_puts_every_template_back(self) :
		self.staff_group()
		before = {SOME : Override(allow=SEND | VIEW), MODS : Override(deny=VIEW), ALL : Override(allow=VIEW)}
		for name in Templates.BUILT_IN :
			self.server.set(GENERAL, before)
			await self.apply(name, GENERAL)
			self.assertNotEqual(self.server.get(GENERAL), before)
			await self.confirmed(await self.run_command("undo"))
			self.assertEqual(self.server.get(GENERAL), before, name)

	async def test_a_category_with_and_without_its_channels(self) :
		self.server.set(SYNCED, {SOME : Override(allow=SEND)})  # not synced
		await self.apply("read-only", CATEGORY)
		self.assertEqual(self.server.order, [CATEGORY])
		self.assertTrue(self.can(OTHER, "send_messages", SYNCED))
		await self.apply("read-only", CATEGORY, inside=True)
		self.assertFalse(self.can(OTHER, "send_messages", SYNCED))

	async def test_every_channel_type(self) :
		"""What panic mode (03-9) does: the template on every channel, through the writer."""
		for name in (Templates.READ_ONLY, Templates.HIDDEN) :
			writer = base.PermissionWriter(self.guild, Templates.plan(self.guild, name, self.guild.channels),
			                               base.Writer.PANIC, None, "Panic mode")
			self.assertEqual(writer.problems(), [])
			await self.finish(writer.start(urgent=True))
			for channel in (GENERAL, VOICE, FORUM, SYNCED) :
				self.assertFalse(self.can(OTHER, "send_messages", channel))
		self.assertFalse(self.can(OTHER, "view_channel", FORUM))

	async def test_names_in_any_case(self) :
		self.assertTrue(Templates.plan(self.guild, " Read-Only ", [self.server.channel(GENERAL)]))


class TestOwnTemplates(base.CommandTestCase) :

	def save(self, name="Event", entries=None, user_id=ADMIN, template_id=None) :
		Templates.save(self.member(user_id), name, entries or {Entry(EVERYONE) : Override(deny=SEND)}, template_id)

	def names(self) :
		return [template.name for template in Templates.custom(GUILD)]

	async def test_saved_and_read_back(self) :
		entries = {Entry(EVERYONE) : Override(deny=SEND), Entry(STAFF) : Override(allow=SEND),
		           Entry(ONE_ROLE, MEMBERS) : Override(VIEW, bits("connect"))}
		self.save(entries=entries)
		self.assertEqual(Templates.get(GUILD, "event").entries, entries)
		row, = Templates.PermissionTemplateTransactions().for_server(GUILD)
		self.assertEqual((row.name, row.created_by), ("Event", ADMIN))
		ServerTransactions().delete_permanent(GUILD)
		self.assertEqual(self.names(), [], "removed with the server")

	async def test_applied_with_the_most_specific_last(self) :
		self.staff_group()
		self.save(entries={Entry(ONE_ROLE, MOD_ROLE) : Override(deny=SEND), Entry(EVERYONE) : Override(deny=SEND),
		                   Entry(STAFF) : Override(allow=SEND | VIEW), Entry(ONE_ROLE, 777) : Override(deny=SEND)})
		self.server.set(GENERAL, {ALL : Override(allow=VIEW), SOME : Override(allow=SEND)})
		await self.confirmed(await self.run_command("template apply", "EVENT", GENERAL))
		self.assertEqual(self.server.get(GENERAL), {
			ALL : Override(allow=VIEW, deny=SEND), MODS : Override(allow=VIEW, deny=SEND), SOME : Override(allow=SEND)})

	async def test_staff_roles_that_dont_exist(self) :
		self.save(entries={Entry(STAFF) : Override(allow=SEND)})
		interaction = await self.run_command("template apply", "Event", GENERAL)
		self.assertIn("no staff roles", interaction.replies[0])

	async def test_locking_the_bot_out_is_refused(self) :
		self.save(entries={Entry(EVERYONE) : Override(deny=VIEW)})
		interaction = await self.run_command("template apply", "Event", GENERAL)
		self.assertIn("lock", interaction.replies[0])
		self.assertIsNone(interaction.confirm)

	async def test_names(self) :
		self.save()
		for name, why in (("event", "already"), ("Read-only", "already"), ("  ", "1 to 32"), ("x" * 33, "1 to 32")) :
			with self.assertRaisesRegex(TemplateError, why) :
				Templates.check_new(GUILD, name)
		self.assertEqual(Templates.check_new(GUILD, " a \n b "), "a b")
		with self.assertRaisesRegex(TemplateError, "built in") :
			Templates.delete(GUILD, "hidden")
		with self.assertRaises(TemplateError) as error :
			Templates.get(GUILD, "@everyone")
		self.assertNotIn("@everyone", str(error.exception))

	async def test_limits(self) :
		with self.assertRaisesRegex(TemplateError, "empty") :
			Templates.save(self.member(ADMIN), "x", {Entry(EVERYONE) : Override()})
		with patch.object(Templates, "MAX_ENTRIES", 1), self.assertRaisesRegex(TemplateError, "1 roles") :
			self.save(entries={Entry(EVERYONE) : Override(SEND), Entry(STAFF) : Override(SEND)})
		self.save()
		with patch.object(Templates, "MAX_TEMPLATES", 1), self.assertRaisesRegex(TemplateError, "Delete one") :
			self.save("Another")

	async def test_nobody_saves_more_than_they_have(self) :
		self.staff_group()
		strong = {Entry(EVERYONE) : Override(allow=bits("manage_webhooks"))}
		with self.assertRaisesRegex(TemplateError, "Manage Webhooks") :
			self.save(entries=strong, user_id=MOD)
		self.save(entries=strong)
		interaction = await self.run_command("template apply", "Event", GENERAL, user_id=MOD)
		self.assertIn("can't hand out", interaction.replies[0])

	async def test_another_servers_templates(self) :
		ServerTransactions().add(GUILD + 1, "owner", "Other", 1, None)
		self.save()
		self.assertEqual(Templates.custom(GUILD + 1), [])
		found = Templates.get(GUILD, "Event")
		self.assertFalse(Templates.PermissionTemplateTransactions().remove(GUILD + 1, found.id))
		self.assertFalse(Templates.PermissionTemplateTransactions().update(GUILD + 1, found.id, "[]"))

	async def test_delete(self) :
		self.save()
		with patch("modules.Permissions.LogRouter") as log :
			interaction = await self.run_command("template delete", "event")
		self.assertEqual((self.names(), interaction.replies), ([], ["Deleted the template **Event**."]))
		self.assertEqual(log.post.call_args.args[2], entries.permission_template(ADMIN, "deleted", "Event"))
		self.assertIn("no template", (await self.run_command("template delete", "event")).replies[0])

	async def test_list_and_autocomplete(self) :
		self.save("Event", {Entry(ONE_ROLE, i) : Override(allow=discord.Permissions.all_channel().value)
		                    for i in (MEMBERS, *range(800, 820))})
		interaction = await self.run_command("template list")
		text = "\n".join(interaction.replies)
		for part in ("**read-only**", "### Event", "**Members**: allow", "deleted role (800)") :
			self.assertIn(part, text)
		self.assertTrue(all(len(reply) <= 2000 for reply in interaction.replies))
		choices = await self.command("template apply")._params["name"].autocomplete(self.interaction(), "e")
		self.assertEqual([choice.value for choice in choices], ["read-only", "hidden", "Event"])
		choices = await self.command("template edit")._params["name"].autocomplete(self.interaction(), "")
		self.assertEqual([choice.value for choice in choices], ["Event"])


class TestEditor(base.CommandTestCase) :

	async def open(self, name="template create", *args, **kwargs) -> TemplateLayout :
		interaction = await self.run_command(name, *args, **kwargs)
		self.assertEqual(len(interaction.views), 1, interaction.replies)
		return interaction.views[0]

	def pick(self, panel, *names) :
		for menu, all_names in MENUS.items() :
			panel.picked[menu] = {name for name in names if name in all_names}

	async def test_create(self) :
		panel = await self.open("template create", "Event  night")
		await panel.pick_groups(self.interaction(), [EVERYONE])
		self.pick(panel, "send_messages", "connect")
		await self.press(panel, "Deny")
		await panel.pick_groups(self.interaction(), [])
		await panel.pick_roles(self.interaction(), [self.guild.get_role(MEMBERS)])
		self.pick(panel, "send_messages", "view_channel")
		await self.press(panel, "Allow")
		self.pick(panel, "view_channel")
		await self.press(panel, "Neutral")
		with patch.object(layout_module, "LogRouter") as log :
			await self.press(panel, "Save")
		self.assertEqual(Templates.get(GUILD, "event night").entries, {
			Entry(EVERYONE) : Override(deny=SEND | bits("connect")), Entry(ONE_ROLE, MEMBERS) : Override(allow=SEND)})
		self.assertEqual(log.post.call_args.args[2], entries.permission_template(ADMIN, "created", "Event night"))
		self.assertTrue(panel.is_finished())

	async def test_everyone_picked_as_a_role(self) :
		panel = await self.open("template create", "x")
		await panel.pick_roles(self.interaction(), [self.guild.default_role])
		self.pick(panel, "send_messages")
		await self.press(panel, "Deny")
		self.assertEqual(panel.entries, {Entry(EVERYONE) : Override(deny=SEND)})

	async def test_start_from_a_channel(self) :
		self.server.set(GENERAL, {ALL : Override(deny=SEND), SOME : Override(allow=SEND), Target(MEMBER, PERSON) : Override(VIEW)})
		panel = await self.open("template create", "Event", channel=self.server.channel(GENERAL))
		self.assertEqual(panel.entries, {Entry(EVERYONE) : Override(deny=SEND), Entry(ONE_ROLE, MEMBERS) : Override(allow=SEND)})
		self.assertIn("1 left out", str([item.content for item in panel.walk_children() if hasattr(item, "content")]))

	async def test_edit(self) :
		Templates.save(self.member(ADMIN), "Event", {Entry(EVERYONE) : Override(deny=SEND)})
		panel = await self.open("template edit", "event")
		await panel.pick_groups(self.interaction(), [EVERYONE])
		self.pick(panel, "send_messages")
		await self.press(panel, "Neutral")
		answer = await self.press(panel, "Save")
		self.assertIn("still empty", answer.replies[0])
		self.pick(panel, "add_reactions")
		await self.press(panel, "Deny")
		await self.press(panel, "Save")
		self.assertEqual(Templates.get(GUILD, "Event").entries, {Entry(EVERYONE) : Override(deny=bits("add_reactions"))})
		self.assertIn("built in", (await self.run_command("template edit", "hidden")).replies[0])

	async def test_deleted_while_editing(self) :
		Templates.save(self.member(ADMIN), "Event", {Entry(EVERYONE) : Override(deny=SEND)})
		panel = await self.open("template edit", "event")
		Templates.delete(GUILD, "Event")
		self.assertIn("deleted meanwhile", (await self.press(panel, "Save")).replies[0])

	async def test_says_what_is_missing(self) :
		panel = await self.open("template create", "x")
		self.assertIn("Pick one or more permissions", (await self.press(panel, "Allow")).replies[0])
		self.pick(panel, "send_messages")
		self.assertIn("Pick who", (await self.press(panel, "Allow")).replies[0])
		await self.press(panel, "Cancel")
		self.assertEqual(Templates.custom(GUILD), [])

	async def test_only_the_person_who_opened_it(self) :
		panel = await self.open("template create", "x")
		self.assertIn("Only the person", (await self.press(panel, "Save", base.OWNER)).replies[0])

	async def test_fits_discords_limits(self) :
		everything = Override(allow=discord.Permissions.all_channel().value)
		panel = TemplateLayout(self.member(ADMIN), "x" * 32, {Entry(ONE_ROLE, i) : everything for i in range(25)}, note="n" * 200)
		self.assertLess(panel.content_length(), 4000)
		self.assertLessEqual(panel.total_children_count, 40)
		panel.role_ids, panel.groups = [MEMBERS, MOD_ROLE], {STAFF}
		panel.render()
		self.assertTrue(panel.to_components())

	async def test_the_menus_hold_every_permission(self) :
		names = [name for menu in MENUS.values() for name in menu]
		self.assertEqual(sorted(names), sorted(Overrides.names_of(discord.Permissions.all_channel().value)))
		self.assertTrue(all(len(menu) <= 25 for menu in MENUS.values()))


if __name__ == "__main__" :
	unittest.main()
