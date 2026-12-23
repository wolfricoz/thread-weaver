"""Tests for the boost thank-you message (classes/boosts/ThankYou.py, overhaul item 16-3).

A new booster is thanked once, in the chosen channel, with the placeholders filled in, and nobody else is pinged.
"""
import asyncio
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import update

from classes.automation import Embeds
from classes.automation.common import Refused
from classes.boosts import ThankYou, Tracking
from classes.kernel import StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from database.database import Boosts
from database.transactions.GdprTransactions import GdprTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_boost_tracking import GUILD, NOW, OLD, SAM, BoostCase
from views.boosts.BoostPanel import BoostPanel, summary

CHANNEL, STAFF = 71, 51


class ThanksCase(BoostCase) :

	def setUp(self) :
		super().setUp()
		self.set_handlers([ThankYou.on_start], [])
		Queue().clear()
		self.addCleanup(Queue().clear)
		self.guild.configure_mock(name="Book@everyoneclub", member_count=10, premium_subscription_count=7, premium_tier=2,
		                          owner_id=1, premium_subscribers=[], premium_subscriber_role=None)
		self.permissions = discord.Permissions.all()
		self.channel = MagicMock(spec=discord.TextChannel, id=CHANNEL, guild=self.guild, mention=f"<#{CHANNEL}>",
		                         type=discord.ChannelType.text, send=AsyncMock())
		self.channel.permissions_for = lambda who : self.permissions
		self.channels = {CHANNEL : self.channel}
		self.guild.get_channel = self.channels.get
		for patcher in (patch.object(ThankYou, "WAIT_SECONDS", 0), patch.object(ThankYou, "LogRouter")) :
			started = patcher.start()
			self.addCleanup(patcher.stop)
		self.log = started.post
		notice = patch.object(ThankYou.PermissionNotice, "notify", AsyncMock())
		self.notify = notice.start()
		self.addCleanup(notice.stop)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)
		ThankYou.set_channel(self.guild, self.channel)

	def member(self, member_id: int = SAM, since=None) :
		member = super().member(member_id, since)
		member.configure_mock(name=f"sam{member_id}", mention=f"<@{member_id}>")
		return member

	async def drain(self) -> None :
		await asyncio.gather(*ThankYou._waiting)
		while not Queue().empty() :
			await Queue().start()

	async def start(self, since=NOW) -> None :
		await self.boost(since=since)
		await self.drain()

	def sent(self) -> list[str] :
		return [call.args[0] for call in self.channel.send.await_args_list]


class TestThanking(ThanksCase) :

	async def test_a_new_booster_is_thanked_once(self) :
		ThankYou.set_message(self.guild, "Hi {user} ({user_name}) of {server}: {boosts}, level {level} {other}", "")
		await self.start()
		await Tracking.compare(self.guild)
		await self.drain()
		self.assertEqual(self.sent(), [f"Hi <@{SAM}> (sam{SAM}) of Book@\u200beveryoneclub: 7, level 2 {{other}}"])

	async def test_only_the_booster_is_pinged(self) :
		await self.start()
		allowed = self.channel.send.await_args.kwargs["allowed_mentions"]
		self.assertEqual((allowed.everyone, allowed.roles, allowed.users), (False, False, [self.members[SAM]]))

	async def test_the_default_text(self) :
		await self.start()
		self.assertIn(f"<@{SAM}> just boosted", self.sent()[0])
		self.assertIn("Boosts: 7 · Level: 2", self.sent()[0])

	async def test_the_number_of_boosts_is_read_when_posting(self) :
		"""Discord sends the server's new count after the boost."""
		await self.boost()
		self.guild.premium_subscription_count = 8
		await self.drain()
		self.assertIn("Boosts: 8", self.sent()[0])

	async def test_a_saved_embed(self) :
		row = Embeds.create(GUILD, "thanks", {"title" : "Boost {boosts}", "description" : "{user}"}, None)
		ThankYou.set_message(self.guild, "", "thanks")
		await self.start()
		self.assertEqual(self.sent(), [None])
		embed = self.channel.send.await_args.kwargs["embed"]
		self.assertEqual((embed.title, embed.description), ("Boost 7", f"<@{SAM}>"))
		with self.assertRaisesRegex(Embeds.InUse, "boost messages: `thank-you`") :
			Embeds.delete(GUILD, row.id)
		ThankYou.set_message(self.guild, "Thanks", "")
		Embeds.delete(GUILD, row.id)

	async def test_a_boost_from_before_isnt_thanked(self) :
		self.member(since=OLD)
		await Tracking.compare(self.guild)
		await self.drain()
		self.assertEqual(self.sent(), [])

	async def test_a_boost_that_only_lapsed_isnt_thanked_again(self) :
		await self.start()
		await self.boost(since=None)
		await self.start(NOW + timedelta(seconds=9))
		self.assertEqual(len(self.sent()), 1)
		await self.boost(since=None)
		GdprTransactions().apply(update(Boosts).values(ended_at=NOW - timedelta(days=4)))
		await self.start(NOW + timedelta(seconds=19))
		self.assertEqual(len(self.sent()), 2, "this is a new boost")


class TestProblems(ThanksCase) :

	async def test_no_channel_no_message(self) :
		ThankYou.set_channel(self.guild, None)
		await self.start()
		self.assertEqual(self.sent(), [])
		self.log.assert_not_called()

	async def test_a_deleted_channel(self) :
		self.channels.clear()
		await self.start()
		self.assertIn("/boost setup", self.log.call_args.args[2].text)
		self.assertIn("That channel was deleted", summary(self.guild))

	async def test_missing_permissions(self) :
		self.permissions = discord.Permissions(view_channel=True)
		await self.start()
		self.assertEqual(self.sent(), [])
		self.assertEqual(self.notify.await_args.kwargs["missing"], ["send_messages"])
		with self.assertRaisesRegex(Refused, "Send Messages") :
			ThankYou.set_channel(self.guild, self.channel)

	async def test_a_text_that_looks_like_a_switch_or_a_number(self) :
		for text in ("yes", "123") :
			ThankYou.set_message(self.guild, text, "")
			self.assertEqual(ThankYou.build(self.member())[0], text)

	async def test_a_refused_message_changes_nothing(self) :
		ThankYou.set_message(self.guild, "Thanks", "")
		for text, embed in (("x" * 1901, ""), ("New", "nothing")) :
			with self.assertRaises(Refused) :
				ThankYou.set_message(self.guild, text, embed)
		self.assertEqual(ThankYou.text(GUILD), "Thanks")
		ThankYou.set_message(self.guild, "", "")
		self.assertIsNone(ThankYou.text(GUILD))
		ThankYou.set_message(self.guild, "x" * 1900, "")
		self.assertEqual(len(ThankYou.text(GUILD)), 1900, "it fits the column")


class TestPanel(ThanksCase) :

	def setUp(self) :
		super().setUp()
		self.staff = self.member(STAFF)
		self.staff.guild_permissions = discord.Permissions(manage_roles=True)
		self.interaction = SimpleNamespace(
			user=self.staff, guild=self.guild, channel=self.channel, followup=SimpleNamespace(send=AsyncMock()),
			response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), send_modal=AsyncMock()))

	async def pick(self, *channels) :
		panel = BoostPanel(self.staff)
		await panel.channel.callback.callback(panel, self.interaction, SimpleNamespace(values=list(channels)))

	async def test_picking_a_channel(self) :
		await self.pick()
		self.assertIsNone(ThankYou.channel_id(GUILD))
		self.assertIn("off", summary(self.guild))
		await self.pick(SimpleNamespace(id=CHANNEL))
		self.assertEqual(ThankYou.channel_id(GUILD), CHANNEL)
		self.permissions = discord.Permissions.none()
		await self.pick(SimpleNamespace(id=CHANNEL))
		self.assertIn("I need", self.interaction.followup.send.await_args.args[0])

	async def test_a_staff_group_that_doesnt_work_in_that_channel(self) :
		ThankYou.set_channel(self.guild, None)
		with patch("views.boosts.BoostPanel.has_scope", return_value=False) :
			await self.pick(SimpleNamespace(id=CHANNEL))
		self.assertIsNone(ThankYou.channel_id(GUILD))

	async def test_the_form_and_the_preview(self) :
		panel = BoostPanel(self.staff)
		await panel.message.callback.callback(panel, self.interaction, None)
		form = self.interaction.response.send_modal.await_args.args[0]
		self.assertEqual(form.text.default, ThankYou.DEFAULT_TEXT)
		labels = [item.description for item in form.children]
		self.assertIn("{boosts}, {level}", labels[0])
		self.assertLessEqual(max(map(len, labels)), 100)
		await form.save(self.interaction, "Hey {user}", "")
		sent = self.interaction.response.send_message.await_args
		self.assertEqual((sent.args[0], sent.kwargs["ephemeral"]), (f"Hey <@{STAFF}>", True))
		self.assertEqual(self.sent(), [], "a preview isn't posted")

	async def test_the_form_keeps_an_answer_without_text(self) :
		ConfigData().add_key(GUILD, ConfigMapping.BOOST_THANKS_EMBED,
		                     Embeds.create(GUILD, "thanks", {"title" : "Hi"}, None).id, overwrite=True)
		panel = BoostPanel(self.staff)
		await panel.message.callback.callback(panel, self.interaction, None)
		form = self.interaction.response.send_modal.await_args.args[0]
		self.assertEqual((form.text.default, form.embed.default), (None, "thanks"))


if __name__ == "__main__" :
	unittest.main()
