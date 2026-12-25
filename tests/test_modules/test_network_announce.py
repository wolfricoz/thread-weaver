"""Tests for announcements in a server network (classes/networks/Announcements.py, views/networks/AnnounceLayout.py,
runbook item 18-3).

Preview first, posted once, no pings, and a report that says for each server whether it worked.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from database.database import create_bot_database

# Importing the cog runs AccessControl() through its premium check, which reads the staff table.
create_bot_database()

import tests.test_modules.api_helpers as api_helpers  # noqa: E402
from classes.automation import Embeds  # noqa: E402
from classes.automation.common import Refused  # noqa: E402
from classes.kernel import StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.PermissionChecks import ERROR, MISSING, NOT_SET  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.networks import Announcements  # noqa: E402
from classes.networks.Announcements import Announcement  # noqa: E402
from classes.permissions import ModuleChecks  # noqa: E402
from database.transactions.EmbedTransactions import EmbedTransactions  # noqa: E402
from modules.Network import NetworkCommands  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping  # noqa: E402
from tests.test_modules.api_helpers import GUILD, OTHER, SetupApiTestCase, channel  # noqa: E402
from tests.test_modules.network_helpers import CLUB, HOME, NetworkCase, OWNER, SAM, SHOP, STAFF, http_error  # noqa: E402
from views.networks.AnnounceLayout import AnnouncePanel  # noqa: E402

NEWS = {HOME : 7100, SHOP : 7200, CLUB : 7300}
KEY = ConfigMapping.NETWORK_ANNOUNCE_CHANNEL


def bits_of(*names: str) -> discord.Permissions :
	return discord.Permissions(**dict.fromkeys(names, True))


class AnnounceCase(NetworkCase) :
	"""Three linked servers, each with an announcement channel."""

	def setUp(self) :
		super().setUp()
		self.net = self.network(self.shop, self.club)
		self.news = {}
		for guild in (self.home, self.shop, self.club) :
			self.news[guild.id] = made = channel(guild, discord.TextChannel, NEWS[guild.id])
			made.send = AsyncMock()
			ConfigData().add_key(guild.id, KEY, made.id, overwrite=True)
		self.cog = NetworkCommands(self.bot)
		self.draft = Announcement(self.bot, self.net)

	def sent(self, guild_id: int) -> list[str] :
		return [call.kwargs["content"] for call in self.news[guild_id].send.await_args_list]

	async def write(self, text: str = "Hello from {server}", embed: str = "", **more) -> None :
		self.draft.write(self.owner(), text, embed, **more)
		await self.draft.look()

	async def publish(self) -> str :
		"""Posts it. Returns the report."""
		tell = AsyncMock()
		await self.draft.post(self.owner(), tell)
		await self.drain()
		tell.assert_awaited_once()
		return "\n".join(tell.await_args.args[0])

	def embed(self, name: str = "news", **data) -> None :
		Embeds.create(HOME, name, {"title" : "News of {server}"} | data, OWNER)


class TestPosting(AnnounceCase) :

	async def test_every_server_gets_it(self) :
		await self.write()
		report = await self.publish()
		for guild_id in NEWS :
			self.assertEqual(self.sent(guild_id), [f"Hello from Server {guild_id}"])
			mentions = self.news[guild_id].send.await_args.kwargs["allowed_mentions"]
			self.assertEqual(mentions.to_dict(), discord.AllowedMentions.none().to_dict())
			self.assertIn(f"✅ Server {guild_id}", report)
		self.assertIn("Posted in 3 of 3 servers", report)

	async def test_other_words_for_one_server(self) :
		await self.write()
		await self.write("Only for the shop, {member_count} members", server_id=SHOP)
		await self.write("New words for everyone")
		await self.publish()
		self.assertEqual((self.sent(HOME), self.sent(SHOP)), (["New words for everyone"], ["Only for the shop, 10 members"]))

	async def test_one_task_per_server_in_the_low_lane(self) :
		await self.write()
		await self.draft.post(self.owner(), AsyncMock())
		self.assertEqual((len(Queue().low_priority_queue), len(Queue().get_queue_items())), (4, 4))

	async def test_a_name_cannot_ping_or_be_filled_in(self) :
		self.shop.name = "@everyone {member_count}"
		await self.write()
		await self.publish()
		self.assertEqual(self.sent(SHOP), ["Hello from @\u200beveryone {member_count}"])

	async def test_an_embed_is_what_the_sender_saw(self) :
		self.embed()
		await self.write("", "news")
		row = EmbedTransactions().by_name(HOME, "news")
		EmbedTransactions().remove(HOME, row.id)
		await self.publish()
		sent = self.news[SHOP].send.await_args.kwargs
		self.assertEqual((sent["content"], sent["embed"].title), (None, "News of Server 280"))

	async def test_what_cannot_be_written(self) :
		for text, embed, says in (("  ", "", "Write a text"), ("Hi", "nothing", "no saved embed")) :
			with self.assertRaisesRegex(Refused, says) :
				self.draft.write(self.owner(), text, embed)

	async def test_only_once(self) :
		await self.write()
		await self.draft.post(self.owner(), AsyncMock())
		for change in (self.draft.post(self.owner(), AsyncMock()), self.write("Again")) :
			with self.assertRaisesRegex(Refused, "posted already") :
				await change
		await self.drain()
		self.assertEqual(len(self.sent(SHOP)), 1)

	async def test_nothing_of_it_is_logged(self) :
		await self.write("Top secret")
		self.news[SHOP].send.side_effect = discord.HTTPException(SimpleNamespace(status=400, reason=""), "Top secret")
		with self.assertLogs(level="ERROR") as logs :
			await self.publish()
		self.assertNotIn("secret", str(logs.output) + self.logged())
		self.assertIn("posted a network announcement in 2 of 3 servers", self.logged(self.home))


class TestWhereItCannotGo(AnnounceCase) :

	async def test_reasons_per_server(self) :
		ConfigData().remove_key(HOME, KEY)
		self.shop.channels.clear()
		self.news[CLUB].permissions_for = lambda who : bits_of("view_channel")
		await self.write()
		self.assertEqual(self.draft.ready, [])
		self.assertIn("No announcement channel", self.draft.servers[HOME])
		self.assertIn("no longer exists", self.draft.servers[SHOP])
		self.assertIn("Send Messages", self.draft.servers[CLUB])
		with self.assertRaisesRegex(Refused, "no server where") :
			await self.draft.post(self.owner(), AsyncMock())

	async def test_an_embed_needs_embed_links(self) :
		self.embed()
		self.news[SHOP].permissions_for = lambda who : bits_of("view_channel", "send_messages")
		await self.write()
		self.assertIn(SHOP, self.draft.ready)
		await self.write("", "news")
		self.assertIn("Embed Links", self.draft.servers[SHOP])

	async def test_discord_refuses(self) :
		self.news[SHOP].send.side_effect = http_error(403)
		self.news[CLUB].send.side_effect = http_error(500)
		await self.write()
		with self.assertLogs(level="ERROR") :
			report = await self.publish()
		self.assertIn("Posted in 1 of 3", report)
		self.assertIn("Server 280: Discord didn't let me", report)
		self.assertIn("Server 380: I don't know whether", report)

	async def test_what_changed_after_the_preview(self) :
		"""Each server is asked again right before it's posted there."""
		changes = {"sold"       : lambda : self.owners.update({SHOP : STAFF}),
		           "module off" : lambda : self.switch(False, SHOP),
		           "no channel" : lambda : ConfigData().remove_key(SHOP, KEY)}
		for name, change in changes.items() :
			with self.subTest(name) :
				self.news[SHOP].send.reset_mock()
				self.draft = Announcement(self.bot, self.net)
				await self.write()
				tell = AsyncMock()
				await self.draft.post(self.owner(), tell)
				change()
				Announcements.Networks.reset()
				await self.drain()
				self.assertEqual(self.sent(SHOP), [])
				self.assertIn("⚠️ Server 280", "\n".join(tell.await_args.args[0]))
				self.owners[SHOP] = OWNER
				self.switch(True, SHOP)
				ConfigData().add_key(SHOP, KEY, NEWS[SHOP], overwrite=True)
				if SHOP not in Announcements.NetworkTransactions().member_ids(self.net.id) :
					Announcements.NetworkTransactions().add_member(self.net.id, SHOP, OWNER)

	async def test_premium_ends(self) :
		await self.write()
		self.premium()
		with self.assertRaisesRegex(Refused, "no premium") :
			await self.draft.post(self.owner(), AsyncMock())
		self.assertFalse(self.draft.posted)
		self.premium(HOME)
		await self.draft.post(self.owner(), AsyncMock())
		self.premium()
		await self.drain()
		self.assertEqual([self.sent(guild_id) for guild_id in NEWS], [[], [], []])

	async def test_a_server_that_was_not_in_the_preview_gets_nothing(self) :
		ConfigData().remove_key(SHOP, KEY)
		await self.write()
		ConfigData().add_key(SHOP, KEY, NEWS[SHOP], overwrite=True)
		report = await self.publish()
		self.assertEqual(self.sent(SHOP), [])
		self.assertIn("Posted in 2 of 3", report)

	async def test_a_report_that_comes_too_late_goes_to_the_log(self) :
		ConfigData().remove_key(SHOP, KEY)
		await self.write()
		await self.draft.post(self.owner(), AsyncMock(side_effect=http_error(401)))
		await self.drain()
		self.assertIn("Server 280: No announcement channel", self.logged(self.home))


class TestPanel(AnnounceCase) :

	async def open(self, text: str = "Hello from {server}", embed: str = "", user=None) :
		"""Runs /network announce and sends the form. Returns the panel and what the member got."""
		opened = self.interaction(user=user)
		await self.cog.announce.callback(self.cog, opened)
		form = opened.response.send_modal.await_args.args[0]
		return await self.submit(form, text, embed, user)

	async def submit(self, form, text: str, embed: str = "", user=None) :
		form.text._value, form.embed._value = text, embed
		sent = self.interaction(user=user)
		await form.on_submit(sent)
		views = [call.kwargs["view"] for call in sent.followup.send.await_args_list if "view" in call.kwargs]
		return views[0] if views else None, sent

	@staticmethod
	def shown(panel) -> str :
		return "\n".join(item.content for item in panel.walk_children() if isinstance(item, discord.ui.TextDisplay))

	@staticmethod
	def button(panel, label: str) :
		return next(item for item in panel.walk_children() if isinstance(item, discord.ui.Button) and label in item.label)

	async def test_the_preview_comes_first(self) :
		panel, sent = await self.open()
		preview = sent.followup.send.await_args.kwargs
		self.assertEqual((preview["content"], preview["ephemeral"]), ("Hello from Server 180", True))
		self.assertIn("Nothing is posted yet", self.shown(panel))
		self.assertEqual([self.sent(guild_id) for guild_id in NEWS], [[], [], []])
		self.assertTrue(Queue().empty())

	async def test_the_form_names_only_what_works_here(self) :
		opened = self.interaction()
		await self.cog.announce.callback(self.cog, opened)
		form = opened.response.send_modal.await_args.args[0]
		said = str([item.description for item in form.children])
		self.assertIn("{server}, {member_count}", said)
		self.assertNotIn("{user}", said)

	async def test_pick_change_and_post(self) :
		panel, _ = await self.open()
		select = next(item for item in panel.walk_children() if isinstance(item, discord.ui.Select))
		select._values = [str(SHOP)]
		click = self.interaction()
		with patch.object(discord.ui.Select, "values", [str(SHOP)]) :
			await select.callback(click)
		self.assertEqual(click.followup.send.await_args.kwargs["content"], "Hello from Server 280")
		click = self.interaction()
		await self.button(panel, "for this server").callback(click)
		form = click.response.send_modal.await_args.args[0]
		self.assertEqual(form.text.default, "Hello from {server}")
		newer, sent = await self.submit(form, "Just for you")
		self.assertEqual(sent.followup.send.await_args.kwargs["content"], "Just for you")
		self.assertIn("With their own words: Server 280", self.shown(newer))
		click = self.interaction()
		await self.button(newer, "Post in 3 servers").callback(click)
		await self.button(panel, "Post in").callback(again := self.interaction())
		await self.drain()
		self.assertIn("Posted in 3 of 3", self.answers(click))
		self.assertIn("posted already", self.answers(again))
		self.assertEqual((self.sent(HOME), self.sent(SHOP)), (["Hello from Server 180"], ["Just for you"]))

	async def test_cancel(self) :
		panel, _ = await self.open()
		post = self.button(panel, "Post in")
		await self.button(panel, "Cancel").callback(self.interaction())
		self.assertIn("Nothing was posted", self.shown(panel))
		await post.callback(self.interaction())
		self.assertTrue(Queue().empty())

	async def test_nowhere_to_post(self) :
		for guild_id in NEWS :
			ConfigData().remove_key(guild_id, KEY)
		panel, _ = await self.open()
		self.assertIn("no server where I can post it", self.shown(panel))
		self.assertFalse([item for item in panel.walk_children() if isinstance(item, discord.ui.Button)])

	async def test_it_fits_with_25_servers(self) :
		panel, _ = await self.open()
		for number in range(25) :
			self.draft.servers[number] = "x" * 200
		panel.announcement = self.draft
		panel.render()
		self.assertLess(len(self.shown(panel)), 4000)

	async def test_who_may_click(self) :
		panel, _ = await self.open()
		boss = self.person(self.home, SAM, permissions=discord.Permissions.all())
		self.assertFalse(await panel.interaction_check(self.interaction(user=boss)))
		self.assertTrue(await panel.interaction_check(self.interaction()))
		staff = self.person(self.home, STAFF, permissions=discord.Permissions(administrator=True))
		panel, _ = await self.open(user=staff)
		self.assertTrue(await panel.interaction_check(self.interaction(user=staff)))
		staff.guild_permissions = discord.Permissions.none()
		self.assertFalse(await panel.interaction_check(self.interaction(user=staff)))
		self.switch(False, HOME)
		self.assertFalse(await panel.interaction_check(self.interaction()))

	async def test_an_error_does_not_quote_the_text(self) :
		panel, _ = await self.open()
		with self.assertLogs(level="ERROR") as logs :
			await panel.on_error(click := self.interaction(), ValueError("Top secret"), None)
		self.assertNotIn("secret", str(logs.output))
		self.assertIn("Something went wrong", self.answers(click))


class TestCommands(AnnounceCase) :

	async def test_only_from_the_home_server(self) :
		answer = await self.run_command(self.cog.announce, self.interaction(self.shop))
		self.assertIn("home server", answer)
		answer = await self.run_command(self.cog.announce, self.interaction(self.foreign))
		self.assertNotIn("Bookshops", answer)

	async def test_only_who_may(self) :
		nobody = self.person(self.home, SAM, permissions=discord.Permissions(manage_guild=True))
		with self.assertRaisesRegex(Refused, "can't post") :
			Announcements.sender_network(nobody)
		with self.assertRaisesRegex(Refused, "can't change") :
			Announcements.set_channel(nobody, self.news[HOME])
		self.assertEqual(StaffScopes.get(StaffScopes.ANNOUNCE).serverwide, True)

	async def test_the_channel(self) :
		ConfigData().remove_key(SHOP, KEY)
		self.assertIn("go to <#7200>", await self.run_command(self.cog.channel, self.interaction(self.shop), channel=self.news[SHOP]))
		self.assertEqual(Announcements.channel_id(SHOP), 7200)
		self.assertIn("no longer gets", await self.run_command(self.cog.channel, self.interaction(self.shop)))
		self.assertIsNone(Announcements.channel_id(SHOP))
		self.news[SHOP].permissions_for = lambda who : bits_of("view_channel")
		with self.assertRaisesRegex(Refused, "Send Messages") :
			Announcements.set_channel(self.owner(self.shop), self.news[SHOP])

	async def test_the_permission_check(self) :
		def status(guild) :
			return [check.status for check in ModuleChecks.networks(guild) if check.title == "Network announcements"]

		self.news[SHOP].permissions_for = lambda who : bits_of("view_channel")
		ConfigData().remove_key(CLUB, KEY)
		self.home.channels.clear()
		self.assertEqual([status(guild) for guild in (self.home, self.shop, self.club, self.foreign)],
		                 [[ERROR], [MISSING], [NOT_SET], []])


class TestChannelRoute(SetupApiTestCase) :

	def test_the_channel(self) :
		path = f"/networks/{GUILD}/channel"
		self.assertEqual(self.ok("PUT", path, {"channel_id" : str(api_helpers.TEXT)}, user=api_helpers.STAFF)["announcements"],
		                 {"channel_id" : str(api_helpers.TEXT), "problem" : None})
		self.refused("PUT", path, {"channel_id" : str(api_helpers.FORUM)}, status=404)
		self.refused("PUT", path, {"channel_id" : str(api_helpers.OTHER_TEXT)}, status=404)
		self.refused("PUT", path, {"channel_id" : None}, user=api_helpers.MEMBER, status=403)
		self.guild.channels.clear()
		self.assertIn("no longer exists", self.ok("GET", f"/networks/{GUILD}")["announcements"]["problem"])
		self.assertIsNone(self.ok("PUT", path, {"channel_id" : None})["announcements"]["channel_id"])
		self.assertIsNone(Announcements.channel_id(OTHER))


if __name__ == "__main__" :
	unittest.main()
