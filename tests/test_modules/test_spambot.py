"""Tests for the spam-bot check (classes/automod/rules/SpamBot.py, views/moderation/SpamBotAlert.py, overhaul item
03-7): three copies of an image trigger it, two don't, and each button under the alert does its job."""
import re
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from tests.test_modules.automod_helpers import AutomodTestCase, CHANNEL, ELSEWHERE, FORBIDDEN, GUILD, MEMBER, ROLE, STAFF

from classes.automod import Rules
from classes.automod.rules import counters, SpamBot
from classes.kernel.EmbedReplies import embed_of
from data.enums.AutoMod import Action
from database.transactions.CaseTransactions import CaseTransactions
from views.moderation import SpamBotAlert
from views.moderation.SpamBotAlert import FALSE_ALARM, KICK, REMOVE, SpamBotButton

NOT_FOUND = discord.NotFound(SimpleNamespace(status=404, reason=""), "gone")


def image(content=b"scam", name="a.png", error=None, size=None) :
	return SimpleNamespace(id=1, filename=name, size=len(content) if size is None else size, width=4, height=4, content_type=None,
	                       read=AsyncMock(return_value=content, side_effect=error))


class SpamBotTestCase(AutomodTestCase) :

	def setUp(self) :
		super().setUp()
		self.now = 1000.0
		patch.object(counters, "monotonic", lambda : self.now).start()

	async def post(self, *images, text="Free stuff", **options) :
		"""One message per image. Returns whether each was removed."""
		return [(await self.send(text=text, attachments=[one], **options)).removed for one in images]


class TestCheck(SpamBotTestCase) :

	async def test_three_copies(self) :
		Rules.add(GUILD, "spam_bot")
		first = self.message("Free STUFF ", attachments=[image()])
		await self.send(first)
		self.assertEqual(await self.post(image(name="other.jpg"), channel=self.elsewhere), [False])
		self.assertEqual((self.cases(), self.logged), ([], []), "two are fine")
		self.assertEqual(await self.post(image(name="new.png")), [True])
		case, = self.cases()
		self.assertEqual((case.type, case.duration), ("timeout", 86400))
		self.assertIn(f"the last one in <#{CHANNEL}>", case.reason)
		self.last.delete.assert_awaited_once()
		self.assertEqual([m.id for m in self.channel.delete_messages.await_args.args[0]], [first.id])
		self.elsewhere.delete_messages.assert_awaited_once()

		alert, = self.logged
		for part in (f"<@{MEMBER}>", f"3 times in <#{CHANNEL}>, <#{ELSEWHERE}>", "timed out for 1 day (case #1)", "Text: Free stuff") :
			self.assertIn(part, alert.text)
		self.assertEqual(alert.file, ("SPOILER_image.png", b"scam"))
		self.assertEqual([item.action for item in alert.view.children], [REMOVE, KICK, FALSE_ALARM])

	async def test_later_copies_only_disappear(self) :
		Rules.add(GUILD, "spam_bot")
		self.assertEqual(await self.post(*(image() for _ in range(6))), [False, False, True, True, True, True])
		self.assertEqual(len(self.cases()), 1)
		self.assertEqual([entry.view is not None for entry in self.logged], [True, False, False, False])

	async def test_what_is_no_spam(self) :
		Rules.add(GUILD, "spam_bot")
		self.assertEqual(await self.post(image(b"aaaa"), image(b"bbbb"), image(b"cccc")), [False] * 3, "as big, but not the same")
		for text in ("one", "two", "three") :
			self.assertEqual(await self.post(image(), text=text), [False])
		for author in (self.person(8), self.person(9)) :
			self.assertEqual(await self.post(image(), image(), author=author), [False] * 2)
		self.assertEqual(await self.post(*(image(name="notes.txt") for _ in range(3)), text="x"), [False] * 3)
		self.assertEqual([await self.removes("just text") for _ in range(4)], [False] * 4)
		self.assertEqual(self.infractions(), [])

	async def test_the_window(self) :
		self.add("spam_bot", copies=2, minutes=10)
		self.assertEqual(await self.post(image()), [False])
		self.now += 601
		self.assertEqual(await self.post(image()), [False])
		self.now += 599
		self.assertEqual(await self.post(image()), [True])

	async def test_staff_and_exempt_roles(self) :
		self.add("spam_bot", roles=[ROLE])
		for author in (self.person(STAFF, manage_messages=True), self.person(9, roles=[ROLE])) :
			self.assertEqual(await self.post(*(image() for _ in range(3)), author=author), [False] * 3)

	async def test_files_that_cannot_be_read(self) :
		"""Then the same size in bytes and pixels, with the same text, is enough."""
		self.add("spam_bot")
		self.assertEqual(await self.post(image(error=NOT_FOUND), image(), image()), [False, False, True])
		big = SpamBot.MAX_BYTES + 1
		images = [image(size=big) for _ in range(3)]
		self.assertEqual(await self.post(*images, text="big"), [False, False, True])
		images[0].read.assert_not_awaited()
		self.assertIsNone(self.logged[-1].file)

	async def test_nothing_is_downloaded_before_it_matters(self) :
		self.add("spam_bot")
		images = [image(), image()]
		await self.post(*images)
		for one in images :
			one.read.assert_not_awaited()

	async def test_without_a_case_there_is_no_case_to_undo(self) :
		self.add("spam_bot", Action.DELETE)
		await self.post(image(), image(), image())
		self.assertEqual([item.action for item in self.logged[0].view.children], [KICK])


class TestButtons(SpamBotTestCase) :

	async def asyncSetUp(self) :
		Rules.add(GUILD, "spam_bot")
		await self.post(image(), image(), image())
		self.alert = self.logged[0]
		self.guild.get_member = {MEMBER : self.member}.get
		self.guild.fetch_member = AsyncMock(side_effect=NOT_FOUND)
		self.member.timed_out_until = discord.utils.utcnow() + timedelta(days=1)
		self.member.edit.reset_mock()
		self.staff = self.person(STAFF, 40, administrator=True, manage_guild=True, moderate_members=True, kick_members=True)

	async def click(self, action, user=None) :
		"""As after a restart: the button is made from its custom id."""
		interaction = self.interaction(user or self.staff, self.guild)
		interaction.channel = self.channel
		interaction.message = SimpleNamespace(content="", embeds=[embed_of(self.alert.text)], author=SimpleNamespace(bot=True))
		interaction.edit_original_response = AsyncMock()
		custom_id = next(item.custom_id for item in self.alert.view.children if item.action == action)
		match = re.fullmatch(SpamBotButton.__discord_ui_compiled_template__, custom_id)
		button = await SpamBotButton.from_custom_id(interaction, MagicMock(), match)
		shown = SimpleNamespace(children=[item.item for item in self.alert.view.children])
		with patch.object(SpamBotAlert.discord.ui.View, "from_message", return_value=shown), \
				patch.object(SpamBotAlert.Cases, "queue_case", SpamBotAlert.Cases.open_case) :
			await button.callback(interaction)
			await self.drain()
		return interaction

	def left(self, interaction) :
		answer = interaction.edit_original_response.await_args.kwargs
		return answer["content"].splitlines()[-1], [item.action for item in answer["view"].children]

	async def test_remove_timeout(self) :
		interaction = await self.click(REMOVE)
		self.assertIsNone(self.member.edit.await_args.kwargs["timed_out_until"])
		self.assertEqual(self.left(interaction), (f"✅ Timeout removed by <@{STAFF}>", [KICK, FALSE_ALARM]))
		self.assertEqual(len(self.cases()), 1)

	async def test_kick(self) :
		interaction = await self.click(KICK)
		self.member.kick.assert_awaited_once()
		self.assertEqual([(case.type, case.moderator_id) for case in self.cases()][0], ("kick", STAFF))
		self.assertEqual(self.left(interaction), (f"✅ Kicked by <@{STAFF}> (case #2)", [FALSE_ALARM]))

	async def test_false_alarm(self) :
		self.assertEqual(len(self.infractions()), 1)
		interaction = await self.click(FALSE_ALARM)
		self.assertIsNone(self.member.edit.await_args.kwargs["timed_out_until"])
		self.assertEqual((self.cases(), self.infractions()), ([], []))
		self.assertEqual(self.left(interaction)[1], [])

	async def test_a_false_alarm_leaves_a_later_timeout(self) :
		self.member.timed_out_until = discord.utils.utcnow() + timedelta(days=5)
		await self.click(FALSE_ALARM)
		self.member.edit.assert_not_awaited()
		self.assertEqual(self.cases(), [])

	async def test_who_may(self) :
		moderator = self.person(20, moderate_members=True)
		for action, user in ((REMOVE, self.person(21)), (KICK, moderator), (FALSE_ALARM, moderator),
		                     (KICK, self.person(MEMBER, kick_members=True))) :
			with self.subTest(action) :
				interaction = await self.click(action, user)
				interaction.response.send_message.assert_awaited_once()
				self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])
		self.member.edit.assert_not_awaited()
		self.member.kick.assert_not_awaited()
		self.left(await self.click(REMOVE, moderator))

	async def test_when_it_cannot_be_done(self) :
		self.member.edit.side_effect = FORBIDDEN
		answers = [await self.click(REMOVE)]
		self.member.timed_out_until = None
		answers.append(await self.click(REMOVE))
		self.guild.get_member = lambda member_id : None
		answers.append(await self.click(KICK))
		CaseTransactions().delete(GUILD, 1)
		answers.append(await self.click(FALSE_ALARM))
		for interaction, text in zip(answers, ("Timeout Members", "aren't timed out", "no longer in the server", "no case #1")) :
			self.assertIn(text, interaction.followup.send.await_args.args[0])
			interaction.edit_original_response.assert_not_awaited()


if __name__ == "__main__" :
	unittest.main()
