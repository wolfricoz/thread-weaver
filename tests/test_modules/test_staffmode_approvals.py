"""Tests for approving staff mode (classes/staffmode/Approvals.py, views/staffmode/ApprovalView.py, runbook item 17-3).

The first answer counts, exactly once; nobody answers their own request; silence is a no after 15 minutes. Everything is
checked at the click: an old button, another server, and someone who may no longer approve get nowhere.
"""
import asyncio
import re
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from tests.test_modules import test_staffmode_sessions as base
from classes.staffmode import Approvals, Sessions, Settings, Setup
from classes.staffmode.Settings import StaffModeError
from database.transactions.AntiNukeTransactions import AntiNukeTransactions
from database.transactions.StaffModeTransactions import StaffModeTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_antinuke import SECOND
from tests.test_modules.test_permission_access import ADMIN, GENERAL, GUILD, MOD, MOD_ROLE, OTHER, OWNER
from tests.test_modules.test_permission_writer import http_error
from tests.test_modules.test_staffmode_settings import APPROVER
from views.staffmode import ApprovalView
from views.staffmode.ApprovalView import AnswerButton, approval_view


class ApprovalCase(base.SessionCase) :
	"""Staff mode with approval, one named approver, and a stand-in for sending messages."""

	def setUp(self) :
		super().setUp()
		self.sent = {}  # who or where: the messages, newest last
		self.changed = {}  # message ID: the text after the answer
		self.closed_dms = set()
		self.client = MagicMock()
		self.client.get_guild = lambda i : self.guild if i == GUILD else None
		self.client.get_partial_messageable = lambda channel_id : SimpleNamespace(
			get_partial_message=lambda message_id : SimpleNamespace(edit=AsyncMock(
				side_effect=lambda **data : self.changed.__setitem__(message_id, data))))
		Approvals.register(self.client)
		for kind in (discord.Member, discord.TextChannel) :
			patcher = base.patch.object(kind, "send", self.sender())
			patcher.start()
			self.addCleanup(patcher.stop)

	def sender(self) :
		case = self

		async def send(target, content=None, **data) :
			if target.id in case.closed_dms :
				raise http_error(403, discord.Forbidden)
			case.sent.setdefault(target.id, []).append((content, data.get("view")))
			number = sum(map(len, case.sent.values()))
			return SimpleNamespace(id=8000 + number, channel=SimpleNamespace(id=target.id))

		return send

	async def set_up(self, *requesters, approval=True) :
		await super().set_up(*requesters, approval=approval)
		Setup.add_approver(self.owner, self.member(APPROVER))
		Setup.set_channel(self.owner, self.server.channel(GENERAL))

	async def click(self, user_id, approve=True, row_id=None, guild_id=None) -> str :
		"""Someone presses a button. The button is made again from its ID, as after a restart. `guild_id`: None in a DM."""
		row_id = row_id or self.session().id
		custom_id = f"fm:staffmode:{'approve' if approve else 'deny'}:{row_id}"
		interaction = SimpleNamespace(client=self.client, guild_id=guild_id, user=SimpleNamespace(id=user_id),
		                              response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
		button = await AnswerButton.from_custom_id(interaction, None, re.fullmatch(ApprovalView.TEMPLATE, custom_id))
		await button.callback(interaction)
		self.assertTrue(interaction.followup.send.await_args.kwargs["ephemeral"])
		return interaction.followup.send.await_args.args[0]

	async def clicks(self, *args, **kwargs) -> str :
		return await self.settled(self.click(*args, **kwargs))


class TestAsking(ApprovalCase) :

	async def test_everyone_who_can_approve_is_asked(self) :
		await self.set_up()
		self.assertIn("sent to everyone", await self.start())
		self.assertFalse(self.elevated())
		self.assertEqual(set(self.sent), {GENERAL, OWNER, APPROVER})
		text, view = self.sent[APPROVER][0]
		self.assertIn(base.REASON, text)
		self.assertIn("**Test:**", text, "a DM doesn't say which server it's about")
		self.assertEqual([item.item.label for item in view.children], ["Approve", "Deny"])
		self.assertIsNone(view.timeout)

	async def test_the_requester_isnt_asked(self) :
		await self.set_up()
		Setup.add_approver(self.owner, self.member(MOD))
		await self.start()
		self.assertNotIn(MOD, self.sent)

	async def test_nobody_can_be_reached(self) :
		await self.set_up()
		self.closed_dms = {GENERAL, OWNER, APPROVER}
		with self.assertRaisesRegex(StaffModeError, "couldn't reach anyone") :
			await self.start()
		self.assertEqual(self.session().status, "denied")

	async def test_a_reason_cant_ping_or_pose(self) :
		await self.set_up()
		await self.settled(Approvals.request(self.member(MOD), 15, "@everyone **hi**\n**Approved** by <@1>"))
		text = self.sent[APPROVER][0][0]
		self.assertNotIn("@everyone", text)
		self.assertNotIn("**Approved**", text)
		self.assertEqual(len(text.split("\n")), 4)


class TestAnswering(ApprovalCase) :

	async def test_approved(self) :
		await self.set_up()
		await self.start()
		self.assertIn("is in staff mode", await self.clicks(APPROVER))
		self.assertTrue(self.elevated())
		row = self.session()
		self.assertEqual((row.status, row.approved_by), ("active", APPROVER))
		self.assertEqual(len(self.changed), 3, "every message says so, and loses its buttons")
		for data in self.changed.values() :
			self.assertIn(f"Approved by <@{APPROVER}>", data["content"])
			self.assertIsNone(data["view"])
		self.assertIn("was approved", self.sent[MOD][-1][0])
		self.assertIn(f"Approved by <@{APPROVER}>", self.logged())

	async def test_denied(self) :
		await self.set_up()
		await self.start()
		self.assertIn("You denied", await self.clicks(OWNER, approve=False))
		self.assertFalse(self.elevated())
		self.assertTrue(self.sent[MOD][-1][0].endswith("\nYour request for staff mode was denied."), self.sent[MOD][-1][0])
		self.assertIn("Denied by", next(iter(self.changed.values()))["content"])
		self.assertIn("answered already", await self.clicks(APPROVER))
		self.assertFalse(self.elevated())

	async def test_the_first_of_two_answers_counts(self) :
		await self.set_up()
		for first, second in ((True, True), (True, False), (False, True)) :
			await self.start()
			results = await self.settled(asyncio.gather(self.click(APPROVER, first), self.click(OWNER, second)))
			with self.subTest(first=first, second=second) :
				self.assertEqual(sum("answered already" in result for result in results), 1)
				self.assertEqual(self.elevated(), first)
			await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
		self.assertEqual(self.server.state.http.add_role.await_count, 2)

	async def test_the_database_decides_who_was_first(self) :
		"""Also when both clicks saw an open request, as after a restart with two processes for a moment."""
		await self.set_up()
		await self.start()
		row = self.session()
		results = await self.settled(asyncio.gather(*(Sessions.begin(self.guild, row, APPROVER) for _ in range(3)),
		                                            return_exceptions=True))
		self.assertEqual(sum(isinstance(result, StaffModeError) for result in results), 2)
		self.assertEqual(self.server.state.http.add_role.await_count, 1)

	async def test_after_a_restart(self) :
		await self.set_up()
		await self.start()
		self.restart()
		self.assertIn("is in staff mode", await self.clicks(APPROVER))

	async def test_nobody_answers_their_own(self) :
		await self.set_up()
		Setup.add_approver(self.owner, self.member(MOD))
		await self.start()
		for approve in (True, False) :
			self.assertIn("your own request", await self.clicks(MOD, approve))
		self.assertEqual(self.session().status, "pending")

	async def test_who_may_not_answer(self) :
		await self.set_up()
		await self.start()
		for user_id in (OTHER, SECOND, ADMIN) :
			self.assertIn("can't approve", await self.clicks(user_id), "Administrator alone isn't enough")
		self.server.state.http.get_member = AsyncMock(side_effect=http_error(404, discord.NotFound))
		self.assertIn("aren't in that server", await self.clicks(123456))
		self.assertIn("no longer exists", await self.clicks(APPROVER, guild_id=77))
		self.assertIn("no longer exists", await self.clicks(APPROVER, row_id=999))
		Setup.remove_approver(self.owner, APPROVER)
		self.assertIn("can't approve", await self.clicks(APPROVER), "they were an approver when it was sent")
		self.assertFalse(self.elevated())

	async def test_a_caught_approver(self) :
		await self.set_up()
		await self.start()
		AntiNukeTransactions().quarantine(GUILD, APPROVER, [1], "kick")
		self.assertIn("anti-nuke", await self.clicks(APPROVER))
		self.assertFalse(self.elevated())

	async def test_an_approver_from_the_database(self) :
		"""Written past the owner, as the dashboard could: that isn't the owner naming someone."""
		await self.set_up()
		self.setting(ConfigMapping.STAFFMODE_APPROVERS, f"{APPROVER},{SECOND}")
		await self.start()
		text = await self.clicks(SECOND)
		self.assertTrue(text.startswith("❌"), text)
		self.assertFalse(self.elevated())

	async def test_the_request_can_no_longer_start(self) :
		await self.set_up()
		await self.start()
		self.server.add_member(MOD, [])  # no longer staff
		self.assertIn("couldn't start", await self.clicks(APPROVER))
		self.assertEqual(self.session().status, "ended")
		self.assertIn("couldn't start", next(iter(self.changed.values()))["content"])


	async def test_denied_with_a_command(self) :
		await self.set_up()
		for work in (lambda : Approvals.end(self.owner, MOD), lambda : Approvals.end_all(self.owner)) :
			await self.start()
			await self.settled(work())
			self.assertEqual(self.session().status, "denied")
			self.assertTrue(self.sent[MOD][-1][0].endswith("\nYour request for staff mode was denied."), self.sent[MOD][-1][0])


class TestSilence(ApprovalCase) :

	async def test_no_answer_is_a_no(self) :
		await self.set_up()
		await self.start()
		self.later(minutes=14)
		await self.looked()
		self.assertEqual(self.session().status, "pending")
		self.later(minutes=15)
		await self.looked()
		self.assertEqual(self.session().status, "denied")
		self.assertIn("nobody answered", next(iter(self.changed.values()))["content"])
		self.assertIn("was denied: nobody answered within 15 minutes.", self.sent[MOD][-1][0])
		self.assertIn("answered already", await self.clicks(APPROVER))

	async def test_a_late_click(self) :
		"""The button is pressed before the minute's check came by."""
		await self.set_up()
		await self.start()
		self.later(minutes=15)
		self.assertIn("Nobody answered within 15 minutes", await self.clicks(APPROVER))
		self.assertEqual(self.session().status, "denied")
		self.assertFalse(self.elevated())

	async def test_switched_off_while_it_waits(self) :
		await self.set_up()
		await self.start()
		await self.settled(Setup.switch(self.owner, False))
		self.assertEqual(self.session().status, "denied")

	async def test_withdrawn(self) :
		await self.set_up()
		await self.start()
		self.assertTrue(Approvals.withdraw(self.guild, MOD))
		self.assertFalse(Approvals.withdraw(self.guild, MOD))
		await self.looked()
		self.assertIn("withdrawn", next(iter(self.changed.values()))["content"])
		self.assertIn("sent to everyone", await self.start())


class TestExtending(ApprovalCase) :

	async def ask_more(self, minutes=15) -> str :
		return await self.settled(Approvals.request_extension(self.member(MOD), minutes, base.REASON))

	async def test_more_time_needs_approval_again(self) :
		await self.set_up()
		await self.start(minutes=15)
		await self.clicks(APPROVER)
		first = self.session()
		self.assertIn("sent to everyone", await self.ask_more())
		self.assertIn("more staff mode", self.sent[APPROVER][-1][0])
		self.assertEqual(self.session(first.id).ends_at, first.ends_at)
		self.assertIn("your own", await self.clicks(MOD))
		self.assertIn("now ends", await self.clicks(OWNER))
		after = self.session(first.id)
		self.assertEqual(after.ends_at - first.ends_at, timedelta(minutes=15))
		action, = base.Scheduler.pending(GUILD, Sessions.END_KIND)
		self.assertEqual(action.run_at, after.ends_at)
		self.assertIn("extended by **15 minutes**", self.logged())

	async def test_not_past_the_maximum(self) :
		await self.set_up()
		with self.assertRaisesRegex(StaffModeError, "aren't in staff mode") :
			await self.ask_more()
		await self.start(minutes=60)
		await self.clicks(APPROVER)
		with self.assertRaisesRegex(StaffModeError, "1 hour at most") :
			await self.ask_more()
		Setup.set_maximum(self.owner, 240)
		await self.ask_more(60)
		with self.assertRaisesRegex(StaffModeError, "already asked") :
			await self.ask_more()
		Setup.set_maximum(self.owner, 60)  # changed before the answer
		self.assertIn("at most", await self.clicks(APPROVER))

	async def test_an_ended_session_isnt_extended(self) :
		await self.set_up()
		await self.start(minutes=15)
		await self.clicks(APPROVER)
		await self.ask_more()
		more = self.session()
		await self.settled(Sessions.end(self.guild, MOD, "ended", "they ended it", MOD))
		self.assertEqual(self.session(more.id).status, "denied")
		self.assertIn("answered already", await self.clicks(APPROVER, row_id=more.id))
		self.assertFalse(self.elevated())

	async def test_without_approval_it_is_immediate(self) :
		await self.set_up(approval=False)
		await self.start(minutes=15)
		self.assertIn("now ends", await self.ask_more())


class TestTheButtons(unittest.IsolatedAsyncioTestCase) :

	async def test_they_fit_the_pattern(self) :
		view = approval_view(123)
		self.assertEqual([item.custom_id for item in view.children], ["fm:staffmode:approve:123", "fm:staffmode:deny:123"])
		self.assertTrue(view.is_persistent())


if __name__ == "__main__" :
	unittest.main()
