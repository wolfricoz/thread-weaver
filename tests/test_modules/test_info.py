"""Tests for /userinfo, /serverinfo, /avatar and /roleinfo (modules/Info.py, overhaul item 13-5).

Real discord.py objects built from the data Discord sends, so what the bot's cache is missing is really missing.
"""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from modules.Info import InfoCommands
from views.utility import InfoLayouts

GUILD, OWNER, MEMBER, BOT, GONE = 1501, 10 ** 17 + 1, 10 ** 17 + 2, 10 ** 17 + 3, 10 ** 17 + 4
ROLE, BOT_ROLE = 1511, 1512
HASH = "a" * 32


def user_data(user_id, name="someone", **extra) :
	return {"id" : str(user_id), "username" : name, "discriminator" : "0", "global_name" : None, "avatar" : None, **extra}


def member_data(user_id, name="someone", roles=(), bot=False, **extra) :
	return {"user" : user_data(user_id, name, bot=bot), "roles" : [str(r) for r in roles], "flags" : 0, "deaf" : False,
	        "mute" : False, "joined_at" : "2024-05-01T10:00:00+00:00", **extra}


def role_data(role_id, name, position, permissions=0, **extra) :
	return {"id" : str(role_id), "name" : name, "position" : position, "permissions" : str(permissions), "color" : 0,
	        "colors" : {"primary_color" : 0, "secondary_color" : None, "tertiary_color" : None}, "hoist" : False,
	        "managed" : False, "mentionable" : False, "flags" : 0, **extra}


def text_of(layout) -> str :
	return "\n".join(item.content for item in layout.walk_children() if isinstance(item, discord.ui.TextDisplay))


def kinds(layout) -> list :
	return [type(item) for item in layout.walk_children()]


class InfoTestCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		self.state = MagicMock(shard_count=1)
		self.state.store_user = self.state.create_user = lambda data, **_ : discord.User(state=self.state, data=data)
		self.guild = self.make_guild(member_count=3, roles=[
			role_data(GUILD, "@everyone", 0),
			role_data(ROLE, "Helpers", 1, discord.Permissions(manage_messages=True, kick_members=True).value,
			          color=0xFF0000, colors={"primary_color" : 0xFF0000, "secondary_color" : None, "tertiary_color" : None}),
			role_data(BOT_ROLE, "A bot", 2, discord.Permissions(administrator=True, kick_members=True).value, managed=True,
			          tags={"bot_id" : str(BOT)})])
		for data in (member_data(OWNER, "owner"), member_data(MEMBER, "mem_ber", [ROLE]), member_data(BOT, "bot", [BOT_ROLE], True)) :
			self.guild._add_member(self.make_member(data))

	def make_guild(self, **data) :
		return discord.Guild(state=self.state, data={"id" : str(GUILD), "name" : "Test *server*", "owner_id" : str(OWNER), **data})

	def make_member(self, data, guild=None) :
		return discord.Member(data=data, guild=guild or self.guild, state=self.state)

	def user(self, user_id=GONE, **extra) :
		return discord.User(state=self.state, data=user_data(user_id, "gone", **extra))


class TestUserInfo(InfoTestCase) :

	async def test_member(self) :
		layout = InfoLayouts.user_info(self.guild.get_member(MEMBER))
		text = text_of(layout)
		self.assertIn(f"<@{MEMBER}> (mem\\_ber)", text)
		self.assertIn(f"**Roles (1):** <@&{ROLE}>", text)
		self.assertIn("**Joined:** <t:1714557600:D>", text)
		self.assertIn("**Account created:** <t:", text)
		self.assertNotIn("Boosting", text)
		self.assertNotIn("**Kind:**", text)
		self.assertEqual(layout.container.accent_colour.value, 0xFF0000)
		self.assertIn("**Kind:** Bot", text_of(InfoLayouts.user_info(self.guild.get_member(BOT))))

	async def test_someone_who_isnt_in_the_server(self) :
		text = text_of(InfoLayouts.user_info(self.user()))
		self.assertIn("not in this server", text)
		self.assertNotIn("Roles", text)

	async def test_roles_and_join_date_missing_from_the_cache(self) :
		member = self.make_member(member_data(GONE, roles=[ROLE, 999], joined_at=None))
		text = text_of(InfoLayouts.user_info(member))
		self.assertIn(f"**Roles (1):** <@&{ROLE}>", text)
		self.assertIn("**Joined:** unknown", text)

	async def test_many_roles_leave_room_for_the_staff_block(self) :
		ids = [10 ** 19 + i for i in range(250)]
		guild = self.make_guild(roles=[role_data(GUILD, "@everyone", 0)] + [role_data(r, "x" * 100, i + 1) for i, r in enumerate(ids)])
		member = self.make_member(member_data(MEMBER, "*" * 32, roles=ids), guild)
		staff = [discord.ui.TextDisplay("Standing: **good**")]
		layout = InfoLayouts.user_info(member, staff_block=staff)
		self.assertIn("**Roles (250):**", text_of(layout))
		self.assertIn("and 220 more", text_of(layout))
		self.assertTrue(text_of(layout).endswith("Standing: **good**"))
		self.assertLess(layout.content_length(), 2000)
		self.assertNotIn("Standing", text_of(InfoLayouts.user_info(member)))

	async def test_a_name_cant_format_or_mention(self) :
		member = self.make_member(member_data(MEMBER, nick="@everyone [x](https://a.b) **b**\n# c"))
		title = text_of(InfoLayouts.user_info(member)).splitlines()[0]
		self.assertNotIn("@everyone", title)
		self.assertIn("\\[x]", title)
		self.assertIn("\\*\\*b", title)
		self.assertTrue(title.endswith("# c"))


class TestServerInfo(InfoTestCase) :

	async def test_server(self) :
		layout = InfoLayouts.server_info(self.guild)
		text = text_of(layout)
		self.assertIn("## Test \\*server\\*", text)
		self.assertIn("**Members:** 3 (bots: 1)", text)
		self.assertIn("**Roles:** 2", text)
		self.assertIn(f"**Owner:** <@{OWNER}>", text)
		self.assertNotIn(discord.ui.Section, kinds(layout), "a section needs a picture, and there is no icon")
		self.assertIn(discord.ui.Section, kinds(InfoLayouts.server_info(self.make_guild(icon=HASH))))

	async def test_members_not_loaded_yet(self) :
		self.guild._member_count = 5000
		self.assertIn("**Members:** 5,000\n", text_of(InfoLayouts.server_info(self.guild)))

	async def test_a_server_that_is_hardly_cached(self) :
		text = text_of(InfoLayouts.server_info(discord.Guild(state=self.state, data={"id" : str(GUILD), "unavailable" : True})))
		self.assertIn("**Owner:** unknown", text)
		self.assertNotIn("Members", text)


class TestAvatar(InfoTestCase) :

	def pictures(self, user) :
		layout = InfoLayouts.avatar(user)
		gallery = next(i for i in layout.walk_children() if isinstance(i, discord.ui.MediaGallery))
		buttons = [i for i in layout.walk_children() if isinstance(i, discord.ui.Button)]
		self.assertEqual([i.media.url for i in gallery.items], [b.url for b in buttons])
		return [b.url for b in buttons]

	async def test_own_server_and_default_avatar(self) :
		self.assertIn("embed/avatars", self.pictures(self.user())[0])
		self.assertIn(f"avatars/{GONE}/{HASH}", self.pictures(self.user(avatar=HASH))[0])
		both = self.pictures(self.make_member(member_data(MEMBER, avatar=HASH)))
		self.assertEqual(len(both), 2)
		self.assertIn(f"guilds/{GUILD}/users/{MEMBER}", both[0])


class TestRoleInfo(InfoTestCase) :

	async def test_role(self) :
		text = text_of(InfoLayouts.role_info(self.guild.get_role(ROLE)))
		self.assertIn("**Members:** 1\n", text)
		self.assertIn("`#ff0000`", text)
		self.assertIn("**Position:** 1 of 2", text)
		self.assertIn("**Key permissions:** Kick, Approve, and Reject Members, Manage Messages", text)
		self.assertNotIn("Managed by", text)

	async def test_administrator_and_managed(self) :
		text = text_of(InfoLayouts.role_info(self.guild.get_role(BOT_ROLE)))
		self.assertTrue(text.endswith("**Key permissions:** Administrator"))
		self.assertIn(f"**Managed by:** <@{BOT}>", text)

	async def test_everyone_and_members_not_loaded(self) :
		self.guild._member_count = 5000
		self.assertIn("**Members:** at least 1\n", text_of(InfoLayouts.role_info(self.guild.get_role(ROLE))))
		self.assertIn("**Members:** 5,000\n", text_of(InfoLayouts.role_info(self.guild.default_role)))

	async def test_a_role_that_isnt_cached(self) :
		role = discord.Role(guild=self.make_guild(), state=self.state, data=role_data(999, "New", 4))
		text = text_of(InfoLayouts.role_info(role))
		self.assertIn("**Members:** at least 0\n", text)
		self.assertNotIn("Position", text)


class TestCommands(InfoTestCase) :

	async def run_command(self, name, *args) :
		inter = MagicMock(guild=self.guild, user=self.guild.get_member(MEMBER))
		inter.response.send_message = AsyncMock()
		await getattr(InfoCommands, name).callback(InfoCommands(None), inter, *args)
		sent = inter.response.send_message.call_args.kwargs
		self.assertTrue(sent["ephemeral"])
		self.assertEqual(sent["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())
		sent["view"].to_components()
		return text_of(sent["view"])

	@patch.dict(ConfigData().data, {str(GUILD) : {}})
	async def test_only_the_asker_sees_it_and_nobody_is_pinged(self) :
		self.assertIn("mem\\_ber", await self.run_command("userinfo"))
		self.assertIn("gone", await self.run_command("userinfo", self.user()))
		self.assertIn("mem\\_ber", await self.run_command("avatar"))
		self.assertIn("Test", await self.run_command("serverinfo"))
		self.assertIn("Helpers", await self.run_command("roleinfo", self.guild.get_role(ROLE)))

	async def test_belongs_to_the_utility_module(self) :
		inter = MagicMock(guild=self.guild)
		with patch.dict(ConfigData().data, {str(GUILD) : {}}) :
			with self.assertRaises(Modules.ModuleDisabled) :
				await InfoCommands(None).interaction_check(inter)
			ConfigData().data[str(GUILD)]["MODULE_UTILITY"] = "ENABLED"
			self.assertTrue(await InfoCommands(None).interaction_check(inter))


if __name__ == "__main__" :
	unittest.main()
