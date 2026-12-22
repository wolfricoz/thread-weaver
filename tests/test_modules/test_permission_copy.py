"""Tests for copying and syncing permissions (classes/permissions/Copy.py, /permissions copy and sync, item 14-3).

Merge never takes an allowed permission away; replace matches the source exactly; categories go as chosen.
"""
import unittest

import discord

from tests.test_modules import test_permission_access as base
from classes.permissions import Copy, Overrides
from classes.permissions.Overrides import MEMBER, Override, ROLE, Target, bits
from tests.test_modules.test_permission_access import (CATEGORY, FORUM, GENERAL, GUILD, MEMBERS, MOD_ROLE, SEND,
                                                       STAFF as PERSON, SYNCED, VIEW, VOICE)

ALL, MODS, SOME, ONE = Target(ROLE, GUILD), Target(ROLE, MOD_ROLE), Target(ROLE, MEMBERS), Target(MEMBER, PERSON)
REACT = bits("add_reactions")


class TestCopy(base.CommandTestCase) :

	async def copy(self, *channels, **options) :
		interaction = await self.run_command("copy", *channels, **options)
		return interaction, await self.confirmed(interaction)

	async def test_merge_adds_and_keeps(self) :
		self.server.set(GENERAL, {ALL : Override(deny=SEND), SOME : Override(allow=VIEW, deny=REACT), ONE : Override(VIEW)})
		self.server.set(FORUM, {SOME : Override(allow=REACT, deny=VIEW), MODS : Override(allow=SEND)})
		interaction, text = await self.copy(GENERAL, FORUM)
		self.assertEqual(self.server.get(FORUM), {
			ALL : Override(deny=SEND), SOME : Override(allow=VIEW | REACT), ONE : Override(VIEW), MODS : Override(allow=SEND)})
		self.assertIn("1 allowed permissions stay allowed", interaction.replies[0])
		self.assertEqual(text, "Copied the permissions of #general: 1 of 1 channel changed.")
		self.assertNotIn(GENERAL, self.server.order)

	async def test_merge_never_removes_an_allowed_permission(self) :
		"""Every mix of allow, deny and neutral in the source and the target."""
		permissions = [1 << i for i in range(9)]
		states = [(a, d) for a in range(3) for d in range(3)]  # source state, target state per permission
		def override(side) :
			return Override(sum(p for p, s in zip(permissions, states) if s[side] == 1),
			                sum(p for p, s in zip(permissions, states) if s[side] == 2))
		self.server.set(GENERAL, {SOME : override(0)})
		self.server.set(FORUM, {SOME : override(1), MODS : override(1)})
		copied = Copy.copy(self.server.channel(GENERAL), [self.server.channel(FORUM)])
		item, = copied.changes
		self.assertEqual(item.before.allow & ~item.after.allow, 0)
		self.assertEqual(override(0).allow & ~item.after.allow, 0, "everything the source allows is there")
		self.assertEqual(override(0).deny & ~item.after.deny, override(0).deny & override(1).allow)
		self.assertEqual(copied.kept, 1)

	async def test_replace_matches_the_source(self) :
		source = {ALL : Override(deny=SEND), ONE : Override(VIEW), SOME : Override(allow=1 << 60)}
		self.use(base.BASE | 1 << 60)
		self.server.set(GENERAL, source)
		self.server.set(FORUM, {ALL : Override(allow=SEND), MODS : Override(allow=SEND)})
		interaction, _ = await self.copy(GENERAL, FORUM, VOICE, replace=True)
		self.assertEqual((self.server.get(FORUM), self.server.get(VOICE)), (source, source))
		self.assertNotIn("stay allowed", interaction.replies[0])
		self.assertIn("**2 channels**", interaction.replies[0])

	async def test_one_role_only(self) :
		self.server.set(GENERAL, {ALL : Override(deny=SEND), SOME : Override(allow=SEND)})
		self.server.set(FORUM, {ALL : Override(allow=SEND), SOME : Override(deny=REACT)})
		await self.copy(GENERAL, FORUM, only=self.guild.get_role(MEMBERS))
		self.assertEqual(self.server.get(FORUM), {ALL : Override(allow=SEND), SOME : Override(allow=SEND, deny=REACT)})
		_, text = await self.copy(GENERAL, FORUM, only=self.guild.get_role(MEMBERS), replace=True)
		self.assertEqual(self.server.get(FORUM), {ALL : Override(allow=SEND), SOME : Override(allow=SEND)})
		self.assertIn("for Members", text)

	async def test_category_only_or_with_its_channels(self) :
		self.server.set(GENERAL, {SOME : Override(allow=SEND)})
		self.server.set(SYNCED, {MODS : Override(allow=SEND)})  # not synced
		await self.copy(GENERAL, CATEGORY)
		self.assertEqual(self.server.order, [CATEGORY])
		self.assertEqual(self.server.get(SYNCED), {MODS : Override(allow=SEND)})
		await self.copy(GENERAL, CATEGORY, inside=True)
		self.assertEqual(self.server.get(SYNCED), {MODS : Override(allow=SEND), SOME : Override(allow=SEND)})

	async def test_synced_channels_are_mentioned(self) :
		self.server.set(GENERAL, {SOME : Override(allow=SEND)})
		interaction, _ = await self.copy(GENERAL, CATEGORY)
		self.assertIn("1 more channel synced", interaction.replies[0])
		self.assertEqual(self.server.get(SYNCED), {SOME : Override(allow=SEND)})

	async def test_from_a_category_onto_its_own_channels(self) :
		self.server.set(CATEGORY, {SOME : Override(allow=SEND)})
		await self.copy(CATEGORY, CATEGORY, inside=True)
		self.assertEqual(self.server.get(SYNCED), {SOME : Override(allow=SEND)})
		self.assertEqual(self.server.order, [SYNCED])

	async def test_onto_itself_or_an_equal_channel(self) :
		self.server.set(GENERAL, {SOME : Override(allow=SEND)})
		self.server.set(FORUM, {SOME : Override(allow=SEND)})
		for target in (GENERAL, FORUM) :
			interaction = await self.run_command("copy", GENERAL, target, replace=True)
			self.assertIn("Nothing would change", interaction.replies[0])

	async def test_names_cant_ping(self) :
		self.server.channel(GENERAL).name = "@everyone"
		self.server.set(GENERAL, {SOME : Override(allow=SEND)})
		interaction, text = await self.copy(GENERAL, FORUM)
		self.assertNotIn("@everyone", interaction.replies[0] + text)


class TestSync(base.CommandTestCase) :

	async def test_a_whole_category(self) :
		second = self.server.add(discord.VoiceChannel, 105, "second", 2, parent=CATEGORY)
		wanted = {ALL : Override(deny=SEND), SOME : Override(allow=SEND)}
		self.server.set(CATEGORY, wanted)
		self.server.set(SYNCED, {MODS : Override(allow=SEND)})
		self.server.set(GENERAL, {MODS : Override(allow=SEND)})
		interaction = await self.run_command("sync", CATEGORY)
		await self.confirmed(interaction)
		self.assertEqual((self.server.get(SYNCED), Overrides.read(second)), (wanted, wanted))
		self.assertTrue(self.server.channel(SYNCED).permissions_synced)
		self.assertEqual(self.server.get(GENERAL), {MODS : Override(allow=SEND)})
		self.assertEqual(self.server.order, [SYNCED, 105])

	async def test_one_channel(self) :
		self.server.add(discord.TextChannel, 105, "second", 0, parent=CATEGORY)
		self.server.set(CATEGORY, {SOME : Override(allow=SEND)})
		await self.confirmed(await self.run_command("sync", SYNCED))
		self.assertEqual((self.server.get(SYNCED), self.server.get(105)), ({SOME : Override(allow=SEND)}, {}))

	async def test_nothing_to_sync(self) :
		self.assertIn("isn't in a category", (await self.run_command("sync", GENERAL)).replies[0])
		self.assertIn("Nothing would change", (await self.run_command("sync", CATEGORY)).replies[0])


if __name__ == "__main__" :
	unittest.main()
