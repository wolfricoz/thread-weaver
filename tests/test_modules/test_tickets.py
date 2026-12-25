"""Tests for opening, closing and reopening tickets (classes/tickets/Tickets.py, the ticket ladder in Nudge.py, /ticket
close and reopen, listeners/Tickets.py, overhaul item 07-3). The server is TicketCase from test_ticket_panels.py.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import select, text

from classes.analytics import Counters
from classes.analytics.Counters import Metric
from classes.automation.common import Refused
from classes.discordcontrollers.forum import KeepAlive, Nudge
from classes.automod.rules.SpamBot import Evidence, SpamBot  # noqa: E402
from classes.kernel import Modules
from classes.support import RetentionPolicy
from classes.tickets import Panels, Tickets
from classes.tickets.common import is_private_ticket
from database.database import Tickets as Row
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.ForumTransactions import ForumTransactions
from database.transactions.KeepAliveTransactions import KeepAliveTransactions
from listeners.MessageLogs import MessageLogs
from listeners.Tickets import TicketListener
from modules.Tickets import TicketCommands
from tests.test_modules import test_ticket_panels as base
from tests.test_modules.test_ticket_panels import (ADMIN, BOT, FORUM, GUILD, HELPER, HELPERS, HIDDEN_FORUM, MEMBER, MEMBER_2,
                                                   OWNER, STAFF_ROOM, SUPPORT, http_error)
from views.tickets.TicketPanel import render

NOW = datetime.now(timezone.utc)


class LifecycleCase(base.TicketCase) :

	def setUp(self) :
		super().setUp()
		Counters.reset()
		self.addCleanup(Counters.reset)

	def rows_of(self) -> list[Row] :
		with self.rows.createsession() as session :
			return list(session.scalars(select(Row).order_by(Row.id)))

	async def open(self, kind=None, user=MEMBER) :
		"""Opens a ticket; returns its record and thread."""
		thread = await Tickets.open_ticket(self.by(user), (kind or self.type()).id)
		return self.rows.by_thread(thread.id), thread

	async def click_panel(self, kind, user=MEMBER, **options) :
		return await self.press(render(self.guild, self.rows.panel(kind.panel_id), [kind])["view"], kind.name, user, **options)

	async def click_ticket(self, action, ticket, user, channel=None) :
		view = {"reopen" : Tickets.TicketControls.reopen_button, "keep" : Tickets.TicketControls.keep_button}.get(
			action, Tickets.TicketControls.controls)(ticket)
		return await self.press(view, {"keep" : "Keep open"}.get(action, action.title()), user,
		                        channel=channel or self.threads.get(ticket.thread_id))

	def counted(self, metric) -> int :
		return sum(count for key, count in Counters._buffer.items() if key[2] == metric.value)

	def quiet(self, ticket, **ago) -> None :
		"""Nothing was said in the ticket for this long."""
		self.rows.update(ticket.id, last_activity_at=NOW - timedelta(**ago))


class TestOpening(LifecycleCase) :

	async def test_a_private_thread_for_the_member_and_the_staff_role(self) :
		kind = self.type()
		click = await self.click_panel(kind)
		ticket, = self.rows_of()
		self.assertIn(f"<#{ticket.thread_id}>", click.answer)
		self.assertEqual((ticket.number, ticket.opener_id, ticket.source, ticket.closed_at), (1, MEMBER, "panel", None))
		created, = self.created
		self.assertEqual((created["type"], created["invitable"]), (discord.ChannelType.private_thread, False))
		self.assertEqual(self.threads[ticket.thread_id].parent_id, SUPPORT)
		self.assertEqual(self.added, [(ticket.thread_id, MEMBER)])
		(_, message), = self.sent
		self.assertTrue(message["content"].startswith(f"<@{MEMBER}> <@&{HELPERS}>\n"))
		self.assertEqual(message["allowed_mentions"].to_dict(), {"parse" : [], "users" : [MEMBER], "roles" : [HELPERS]})
		self.assertEqual(self.counted(Metric.TICKETS_OPENED), 1)

	async def test_the_notice_is_true_and_always_there(self) :
		kind = self.type()
		Panels.set_opening(self.by(), kind, "#{ticket} for {user_name} " + "{server}" * 100)
		await self.open(kind)
		content = self.sent[0][1]["content"]
		self.assertIn("#1 for user5 Bookclub", content)
		self.assertLessEqual(len(content), 2000)
		self.assertTrue(content.endswith(Tickets.notice(self.guild, self.rows.type(kind.id))))
		self.assertIn("I don't store what is written here", content)
		self.assertIn("90 days after it closes", content)
		self.assertNotIn("transcript", content.lower())
		self.assertNotIn("copy", content.lower())

	async def test_the_form_comes_first(self) :
		kind = self.type()
		Panels.set_form(self.by(), kind, ["What happened?", "Proof (optional)"])
		click = await self.click_panel(kind)
		self.assertEqual((click.modal.title, self.created), ("Help", []))
		for field, value in zip(click.modal.fields, ("@everyone help", "")) :
			field._value = value
		sent = base.Click(self.guild, self.by(MEMBER))
		await click.modal.on_submit(sent)
		await self.drain()
		self.assertIn("Your ticket is open", sent.answer)
		embed = self.sent[0][1]["embed"]
		self.assertEqual([(f.name, f.value) for f in embed.fields], [("What happened?", "@everyone help"),
		                                                             ("Proof", "*No answer*")])

	async def test_what_a_member_wrote_isnt_logged_when_it_fails(self) :
		kind = self.type()
		Panels.set_form(self.by(), kind, ["What happened?"])
		click = await self.click_panel(kind)
		click.modal.fields[0]._value = "my secret"
		sent = base.Click(self.guild, self.by(MEMBER))
		with self.assertLogs(level="DEBUG") as logs, patch.object(Tickets, "_make_thread", side_effect=RuntimeError("no")) :
			await click.modal.on_submit(sent)
			await self.drain()
		self.assertIn("went wrong", sent.answer)
		self.assertNotIn("my secret", "\n".join(logs.output))
		self.assertEqual(self.rows_of(), [], "a failed ticket doesn't block the next one")

	async def test_one_open_ticket_per_type(self) :
		kind, other = self.type("Help"), self.type("Report")
		await self.click_panel(kind)
		self.assertIn("already have an open ticket", (await self.click_panel(kind)).answer)
		await self.click_panel(other)
		await self.click_panel(kind, user=MEMBER_2)
		self.assertEqual([(t.number, t.opener_id) for t in self.rows_of()], [(1, MEMBER), (2, MEMBER), (3, MEMBER_2)])

	async def test_two_clicks_at_once(self) :
		kind = self.type()
		results = await asyncio.gather(*(Tickets.open_ticket(self.by(MEMBER), kind.id) for _ in range(4)),
		                               return_exceptions=True)
		self.assertEqual(sum(isinstance(result, Refused) for result in results), 3)
		self.assertEqual((len(self.rows_of()), len(self.created)), (1, 1))

	async def test_the_database_refuses_the_second(self) :
		"""Two bots, or two threads of one: both pass the checks before either has saved."""
		kind = self.type()
		first, second = await asyncio.gather(*(asyncio.to_thread(self.rows.open, GUILD, kind.id, MEMBER, "panel")
		                                       for _ in range(2)))
		self.assertEqual({first is None, second is None}, {True, False})
		with patch.object(Tickets, "_open_one", new=AsyncMock(return_value=None)) :
			with self.assertRaisesRegex(Refused, "already have") :
				await Tickets.open_ticket(self.by(MEMBER), kind.id)
		self.assertEqual(self.created, [])

	async def test_a_ticket_that_was_never_finished(self) :
		kind = self.type()
		stuck = self.rows.open(GUILD, kind.id, MEMBER, "panel")
		self.rows.update(stuck.id, opened_at=NOW - timedelta(minutes=11))
		ticket, _ = await self.open(kind)
		self.assertEqual([t.id for t in self.rows_of()], [ticket.id])

	async def test_when_discord_refuses(self) :
		kind = self.type()
		self.fails["create"] = http_error(400)
		self.assertIn("Discord didn't let me", (await self.click_panel(kind)).answer)
		del self.fails["create"]
		self.fails["send"] = http_error(403, discord.Forbidden)
		self.assertIn("Discord didn't let me", (await self.click_panel(kind)).answer)
		self.assertEqual((self.rows_of(), self.threads), ([], {}), "nothing is left behind")

	async def test_a_type_that_broke_since_it_was_set_up(self) :
		kind = self.type()
		self.server.override(SUPPORT, self.server.allow(GUILD, "manage_threads"))
		for _ in range(2) :
			click = await self.click_panel(kind)
			self.assertIn("staff have been told", click.answer)
			self.assertNotIn("Manage Threads", click.answer, "that's for staff")
		self.assertEqual(self.logged().count("everyone could read every ticket there"), 1, "once an hour")
		self.log.return_value = False
		Tickets.reset()
		self.assertIn("tell the server's staff", (await self.click_panel(kind)).answer)
		self.assertEqual(self.created, [])

	async def test_a_member_who_cant_see_the_channel(self) :
		kind = self.type(channel=STAFF_ROOM)
		self.assertIn("no access", (await self.click_panel(kind)).answer)

	async def test_opening_many(self) :
		kind = self.type()
		for _ in range(5) :
			ticket, thread = await self.open(kind)
			await Tickets.close(ticket, thread, self.by(MEMBER), None)
		with self.assertRaisesRegex(Refused, "Try again in an hour") :
			await self.open(kind)

	async def test_numbers_arent_used_again(self) :
		kind = self.type()
		ticket, thread = await self.open(kind)
		await Tickets.close(ticket, thread, None, None)
		self.rows.discard(ticket.id)
		self.assertEqual((await self.open(kind))[0].number, 2)

	async def test_the_thread_was_deleted_while_the_bot_was_away(self) :
		kind = self.type()
		ticket, thread = await self.open(kind)
		self.gone(thread)
		self.assertIn("Your ticket is open", (await self.click_panel(kind)).answer)
		self.assertIsNotNone(self.rows.get(ticket.id).closed_at)


class TestForumTickets(LifecycleCase) :

	async def test_the_member_is_warned_before_anything_is_posted(self) :
		kind = self.type(channel=FORUM)
		click = await self.click_panel(kind)
		self.assertIn("Everyone on the server can read it", click.answer)
		self.assertEqual((self.created, self.rows_of()), ([], []))
		confirm = base.Click(self.guild, self.by(MEMBER))
		await click.views[0].children[0].callback(confirm)
		await self.drain()
		self.assertIn("Your ticket is open", confirm.answer)
		self.assertIn("This ticket is not private. Everyone on the server can read it", self.sent[0][1]["content"])

	async def test_a_forum_not_everyone_sees(self) :
		kind = self.type(channel=HIDDEN_FORUM)
		self.assertIn(f"Everyone who can see <#{HIDDEN_FORUM}>", Tickets.who_reads(self.guild, kind))

	async def test_closing_marks_the_post_so_it_stays_closed(self) :
		ticket, thread = await self.open(self.type(channel=FORUM))
		self.assertEqual(ForumThreadTransactions().get(thread.id).owner_id, MEMBER)
		await Tickets.close(ticket, thread, self.by(HELPER), "Done")
		self.assertTrue(thread.archived and thread.locked)
		self.assertIsNotNone(ForumThreadTransactions().get(thread.id).closed_at)
		self.assertTrue(KeepAlive.stays_closed(thread.id))

	async def test_the_forums_own_ladder_leaves_tickets_alone(self) :
		ticket, thread = await self.open(self.type(channel=FORUM))
		post = self.thread(8000, self.channel(FORUM), owner_id=MEMBER)
		ForumTransactions().add(FORUM, GUILD, "help")
		ForumTransactions().set_settings(FORUM, nudge_enabled=True)
		ForumThreadTransactions().add(post.id, GUILD, FORUM, MEMBER)
		for thread_id in (thread.id, post.id) :
			ForumThreadTransactions().update(thread_id, last_activity_at=NOW - timedelta(days=30))
		with patch.object(Nudge, "step", new=MagicMock()) as step, patch.object(Nudge, "Queue") :
			self.assertEqual(Nudge.check_forum(self.channel(FORUM), ForumTransactions().get(FORUM)), 1)
		step.assert_called_once_with(post)


class TestClosing(LifecycleCase) :

	async def test_close_with_a_reason(self) :
		ticket, thread = await self.open()
		click = await self.click_ticket("close", ticket, HELPER)
		click.modal.reason._value = "Sorted @everyone"
		sent = base.Click(self.guild, self.by(HELPER))
		await click.modal.on_submit(sent)
		await self.drain()
		self.assertIn("Closed ticket #1", sent.answer)
		closed = self.rows.get(ticket.id)
		self.assertEqual((closed.closed_by, closed.close_reason), (HELPER, "Sorted @everyone"))
		self.assertTrue(thread.archived and thread.locked)
		channel_id, message = self.sent[-1]
		self.assertEqual((channel_id, message["allowed_mentions"].to_dict()), (thread.id, {"parse" : []}))
		self.assertIn("Sorted", message["content"])
		self.assertEqual(self.counted(Metric.TICKETS_CLOSED), 1)

	async def test_who_may_close(self) :
		ticket, thread = await self.open()
		self.assertIn("Only the member", (await self.click_ticket("close", ticket, MEMBER_2)).answer)
		with self.assertRaisesRegex(Refused, "Only the member") :
			await Tickets.close_by(ticket.id, self.guild, self.by(MEMBER_2), None)
		for user in (MEMBER, HELPER, OWNER) :
			self.assertIsNotNone((await self.click_ticket("close", ticket, user)).modal)

	async def test_the_log_says_neither_who_opened_it_nor_why_it_closed(self) :
		"""More staff can read the log than the ticket, and it can be about one of them."""
		ticket, thread = await self.open(self.type("Report a moderator"))
		await Tickets.close(ticket, thread, self.by(MEMBER), "It was user4")
		text_ = self.logged()
		self.assertIn("Ticket #1 (<#7001>), Report a moderator: **opened**", text_)
		self.assertIn("**closed** by the member who opened it", text_)
		self.assertNotIn(f"<@{MEMBER}>", text_)
		self.assertNotIn("user4", text_)

	async def test_closing_twice(self) :
		ticket, thread = await self.open()
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		with self.assertRaisesRegex(Refused, "already closed") :
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertIn("already closed", (await self.click_ticket("close", ticket, HELPER)).answer)
		self.assertEqual(self.counted(Metric.TICKETS_CLOSED), 1)

	async def test_when_discord_refuses_it_stays_open(self) :
		ticket, thread = await self.open()
		self.fails["edit_thread"] = http_error(500)
		with self.assertRaisesRegex(Refused, "didn't let me close") :
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertIsNone(self.rows.get(ticket.id).closed_at)
		self.assertEqual(len(self.deleted), 1, "the message that said it was closed")
		self.server.override(SUPPORT, self.server.deny(base.BOT_ROLE, "manage_threads"))
		with self.assertRaisesRegex(Refused, "Manage Threads") :
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertEqual(self.notice.call_args.kwargs["missing"], ["manage_threads"])
		self.assertEqual(self.counted(Metric.TICKETS_CLOSED), 0)

	async def test_a_step_before_archiving(self) :
		"""Where transcripts (07-5) hook in: the thread is still open then."""
		seen = []

		async def broken(ticket, thread) :
			raise RuntimeError("no")

		async def hook(ticket, thread) :
			seen.append((ticket.closed_at is not None, thread.archived))

		with patch.object(Tickets, "BEFORE_ARCHIVE", [broken, hook]), self.assertLogs(level="ERROR") :
			ticket, thread = await self.open()
			await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertEqual((seen, thread.archived), ([(True, False)], True))

	async def test_a_deleted_thread(self) :
		ticket, thread = await self.open()
		bot = SimpleNamespace(get_guild=lambda _ : self.guild)
		await TicketListener(bot).on_raw_thread_delete(SimpleNamespace(thread_id=thread.id, guild_id=GUILD))
		self.assertIsNotNone(self.rows.get(ticket.id).closed_at)
		self.assertIn("its thread was deleted", self.logged())
		await TicketListener(bot).on_raw_thread_delete(SimpleNamespace(thread_id=1, guild_id=GUILD))

	async def test_a_type_with_open_tickets_stays(self) :
		kind = self.type()
		ticket, thread = await self.open(kind)
		with self.assertRaisesRegex(Refused, "1 open ticket") :
			Panels.remove_type(self.by(), kind)
		with self.assertRaisesRegex(Refused, "1 open ticket") :
			await Panels.delete_panel(self.by(), self.rows.panel(kind.panel_id))
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		Panels.remove_type(self.by(), kind)
		with self.assertRaisesRegex(Refused, "was removed") :
			await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))

	async def test_commands(self) :
		ticket, thread = await self.open()
		close, reopen = (self.command(TicketCommands, name, HELPER, channel=channel, channel_id=channel.id)
		                 for name, channel in (("close", thread), ("reopen", self.channel(SUPPORT))))
		elsewhere = self.command(TicketCommands, "close", HELPER, channel_id=SUPPORT)
		self.assertIn("Use this in a ticket", (await elsewhere()).answer)
		self.assertIn("Closed ticket #1", (await close("Done")).answer)
		self.assertIn("no record of ticket #9", (await reopen(9)).answer)
		self.assertIn("Reopened ticket #1", (await reopen(1)).answer)
		self.assertFalse(thread.archived or thread.locked)


class TestClaiming(LifecycleCase) :

	async def test_claim_shows_who_handles_it(self) :
		ticket, thread = await self.open()
		self.assertIn("You claimed", (await self.click_ticket("claim", ticket, HELPER)).answer)
		self.assertEqual(self.rows.get(ticket.id).claimed_by, HELPER)
		self.assertIn(f"<@{HELPER}> is handling this ticket", self.sent[-1][1]["content"])
		self.assertEqual(self.sent[-1][1]["allowed_mentions"].to_dict(), {"parse" : []})
		(message_id, edit), = self.edits
		self.assertEqual((message_id, [item.item.label for item in edit["view"].children]),
		                 (ticket.controls_id, ["Unclaim", "Close"]))
		self.assertIn(f"**claimed** by <@{HELPER}>", self.logged())
		await Tickets.close(self.rows.get(ticket.id), thread, self.by(MEMBER), None)
		self.assertIn(f"by the member who opened it (claimed by <@{HELPER}>)", self.logged())

	async def test_who_may_claim(self) :
		kind = self.type()
		ticket, _ = await self.open(kind)
		for user in (MEMBER, MEMBER_2) :
			self.assertIn("Only staff", (await self.click_ticket("claim", ticket, user)).answer)
		own, _ = await self.open(kind, user=HELPER)
		self.assertIn("your own ticket", (await self.click_ticket("claim", own, HELPER)).answer)
		self.assertIsNone(self.rows.get(ticket.id).claimed_by)

	async def test_two_at_once(self) :
		ticket, _ = await self.open()
		results = await asyncio.gather(*(Tickets.claim_by(ticket.id, self.guild, self.by(user)) for user in (HELPER, OWNER)),
		                               return_exceptions=True)
		self.assertEqual(sum(isinstance(result, Refused) for result in results), 1)
		self.assertIn("already claimed this ticket", str([r for r in results if isinstance(r, Refused)][0]))
		again = await self.click_ticket("claim", ticket, self.rows.get(ticket.id).claimed_by)
		self.assertIn("You already claimed", again.answer)

	async def test_only_the_claimer_and_seniors_unclaim(self) :
		ticket, _ = await self.open()
		await Tickets.claim_by(ticket.id, self.guild, self.by(OWNER))
		ticket = self.rows.get(ticket.id)
		for user in (HELPER, MEMBER) :
			self.assertIn("Only <@", (await self.click_ticket("unclaim", ticket, user)).answer)
			with self.assertRaises(Refused) :
				await Tickets.unclaim_by(ticket.id, self.guild, self.by(user))
		self.assertEqual(self.rows.get(ticket.id).claimed_by, OWNER)
		self.assertIn("can be claimed again", (await self.click_ticket("unclaim", ticket, OWNER)).answer)
		await Tickets.claim_by(ticket.id, self.guild, self.by(HELPER))
		self.assertIn("can be claimed again", (await self.click_ticket("unclaim", self.rows.get(ticket.id), OWNER)).answer)
		self.assertIn(f"released this ticket from <@{HELPER}>", self.sent[-1][1]["content"])
		self.assertIn("**released**", self.logged())

	async def test_a_closed_ticket_cant_be_claimed(self) :
		ticket, thread = await self.open()
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertIn("already closed", (await self.click_ticket("claim", ticket, HELPER)).answer)
		self.assertFalse(self.rows.claim(ticket.id, HELPER))

	async def test_the_claim_counts_when_the_buttons_cant_change(self) :
		ticket, _ = await self.open()
		self.fails["send"] = http_error(500)
		self.assertIn("You claimed", (await self.click_ticket("claim", ticket, HELPER)).answer)
		self.assertEqual(self.rows.get(ticket.id).claimed_by, HELPER)

	async def test_commands(self) :
		ticket, thread = await self.open()
		claim, unclaim = (self.command(TicketCommands, name, HELPER, channel=thread, channel_id=thread.id)
		                  for name in ("claim", "unclaim"))
		self.assertIn("You claimed", (await claim()).answer)
		self.assertIn("can be claimed again", (await unclaim()).answer)
		self.assertIn("Nobody has claimed", (await unclaim()).answer)


class TestReopening(LifecycleCase) :

	async def closed(self, kind=None) :
		ticket, thread = await self.open(kind)
		await Tickets.close(ticket, thread, self.by(HELPER), "Done")
		return ticket, thread

	async def test_reopen(self) :
		ticket, thread = await self.closed()
		self.assertIsNone(self.guild.get_thread(thread.id), "archived threads aren't in discord.py's memory")
		self.assertIn("Only the member", (await self.click_ticket("reopen", ticket, MEMBER_2)).answer)
		self.assertIn("Reopened", (await self.click_ticket("reopen", ticket, MEMBER)).answer)
		again = self.rows.get(ticket.id)
		self.assertEqual((again.closed_at, again.closed_by, again.close_reason, again.controls_id), (None, None, None, 9003))
		self.assertFalse(thread.archived or thread.locked)
		self.assertIn("already open", (await self.click_ticket("reopen", ticket, MEMBER)).answer)

	async def test_not_next_to_another_open_one(self) :
		kind = self.type()
		ticket, thread = await self.closed(kind)
		await self.open(kind)
		self.assertIn("another open ticket", (await self.click_ticket("reopen", ticket, HELPER)).answer)
		self.assertTrue(thread.archived)

	async def test_when_discord_refuses_it_stays_closed(self) :
		ticket, _ = await self.closed()
		self.fails["edit_thread"] = http_error(403, discord.Forbidden)
		self.assertIn("didn't let me reopen", (await self.click_ticket("reopen", ticket, MEMBER)).answer)
		self.assertEqual(self.rows.get(ticket.id).close_reason, "Done")

	async def test_the_thread_is_gone(self) :
		ticket, thread = await self.closed()
		self.gone(thread)
		self.assertIn("was deleted", (await self.click_ticket("reopen", ticket, MEMBER, thread)).answer)

	async def test_the_record_is_gone(self) :
		ticket, thread = await self.closed()
		self.rows.discard(ticket.id)
		self.assertIn("no longer have a record", (await self.click_ticket("reopen", ticket, MEMBER)).answer)


class TestQuietTickets(LifecycleCase) :

	async def check(self) -> int :
		count = Tickets.check_quiet(self.guild)
		await self.drain()
		return count

	async def test_closes_after_three_quiet_days(self) :
		ticket, thread = await self.open()
		self.quiet(ticket, days=1, hours=23)
		self.assertEqual(await self.check(), 0)
		self.quiet(ticket, days=2)
		self.assertEqual(await self.check(), 1)
		self.assertIn("closes in 24 hours", self.sent[-1][1]["content"])
		self.assertEqual(self.sent[-1][1]["allowed_mentions"].to_dict(), {"parse" : [], "users" : [MEMBER]})
		self.assertEqual(await self.check(), 0, "not twice")
		self.rows.update(ticket.id, nudged_at=NOW - timedelta(days=1))
		await self.check()
		closed = self.rows.get(ticket.id)
		self.assertEqual((closed.closed_by, closed.close_reason), (None, "It was quiet for 3 days."))
		self.assertTrue(thread.archived)

	async def test_a_message_starts_over(self) :
		ticket, thread = await self.open()
		self.rows.update(ticket.id, nudge_stage=1, nudged_at=NOW - timedelta(days=5), last_activity_at=NOW - timedelta(days=9))
		message = MagicMock(channel=thread, guild=self.guild, created_at=NOW, author=SimpleNamespace(bot=True))
		message.is_system.return_value = False
		await TicketListener(None).on_message(message)
		self.assertEqual(self.rows.get(ticket.id).nudge_stage, 1, "the bot's own messages don't count")
		message.author = self.by(HELPER)
		await TicketListener(None).on_message(message)
		self.assertEqual((self.rows.get(ticket.id).nudge_stage, await self.check()), (0, 0))
		message.guild = None  # a DM
		message.channel = MagicMock(spec=discord.DMChannel)
		await TicketListener(None).on_message(message)

	async def test_a_message_while_the_bot_was_away(self) :
		ticket, thread = await self.open()
		self.quiet(ticket, days=5)
		self.history[thread.id] = [SimpleNamespace(author=SimpleNamespace(bot=False), is_system=lambda : False,
		                                           created_at=NOW - timedelta(hours=1))]
		sent = len(self.sent)
		await self.check()
		self.assertEqual((len(self.sent), self.rows.get(ticket.id).nudge_stage), (sent, 0))

	async def test_keep_open(self) :
		ticket, _ = await self.open()
		self.quiet(ticket, days=3)
		await self.check()
		self.assertIn("Only the member", (await self.click_ticket("keep", ticket, MEMBER_2)).answer)
		click = await self.click_ticket("keep", ticket, MEMBER)
		self.assertIsNone(click.edited["view"])
		self.assertEqual((self.rows.get(ticket.id).nudge_stage, await self.check()), (0, 0))

	async def test_archived_and_deleted_threads(self) :
		archived, thread = await self.open(self.type("A"))
		thread.archived = True
		self.guild._remove_thread(thread)
		deleted, other = await self.open(self.type("B"))
		self.gone(other)
		for ticket in (archived, deleted) :
			self.quiet(ticket, days=3)
		await self.check()
		self.assertEqual(self.rows.get(archived.id).nudge_stage, 1)
		self.assertIsNotNone(self.rows.get(deleted.id).closed_at)

	async def test_a_ticket_staff_keep_alive(self) :
		ticket, thread = await self.open()
		self.quiet(ticket, days=9)
		KeepAliveTransactions().add(thread.id, GUILD, False, HELPER)
		self.assertEqual(await self.check(), 0)

	async def test_a_kept_channel_doesnt_open_closed_tickets(self) :
		ticket, thread = await self.open()
		KeepAliveTransactions().add(SUPPORT, GUILD, True, HELPER)
		kept = KeepAlive.Kept(GUILD)
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertFalse(await KeepAlive.open_again(thread, kept))
		self.rows.discard(ticket.id)
		self.assertFalse(await KeepAlive.open_again(thread, kept), "also after its record was deleted")
		self.assertTrue(thread.archived)


class TestPrivacy(LifecycleCase) :

	async def test_nothing_from_a_private_ticket_in_the_message_log(self) :
		_, private = await self.open(self.type("Private"))
		_, public = await self.open(self.type("Public", channel=FORUM))
		logs = MessageLogs(SimpleNamespace(get_guild=lambda _ : self.guild))
		message = SimpleNamespace(author=self.by(MEMBER), content="secret", attachments=[], stickers=[], embeds=[],
		                          created_at=NOW, edited_at=discord.utils.utcnow(), jump_url="link", id=5)
		self.log.reset_mock()
		with patch.object(Modules, "is_enabled", return_value=True) :
			for thread in (private, public) :
				await logs.on_raw_message_delete(SimpleNamespace(
					guild_id=GUILD, channel_id=thread.id, message_id=5, cached_message=message))
				await logs.on_raw_message_edit(SimpleNamespace(
					guild_id=GUILD, channel_id=thread.id, cached_message=None, message=message))
			self.assertEqual(self.log.call_count, 2)
			self.assertNotIn(f"<#{private.id}>", self.logged())

	async def test_a_spam_alert_quotes_nothing_from_a_private_ticket(self) :
		_, private = await self.open(self.type("Private"))
		_, public = await self.open(self.type("Public", channel=FORUM))
		seen = SimpleNamespace(text="secret", message=SimpleNamespace(author=self.by(MEMBER), guild=self.guild))
		done = SimpleNamespace(repeat=False, case=None, deleted=True, problem=None)
		for places, quoted in (((public.id,), True), ((public.id, private.id), False)) :
			evidence = Evidence(places, 3, ("SPOILER_image.png", b"image"))
			entry = SpamBot({}).entry(seen, SimpleNamespace(data=evidence), done)
			self.assertEqual(("secret" in entry.text, entry.file is not None), (quoted, quoted))

	async def test_private_tickets_are_recognised_without_their_record(self) :
		ticket, thread = await self.open()
		self.guild._remove_thread(thread)
		self.assertTrue(is_private_ticket(self.guild, thread.id), "archived, so from its record")
		self.guild._add_thread(thread)
		self.rows.discard(ticket.id)
		self.assertTrue(is_private_ticket(self.guild, thread.id))
		staff_thread = self.thread(8001, self.channel(SUPPORT), owner_id=HELPER)
		self.assertFalse(is_private_ticket(self.guild, staff_thread.id))
		self.assertFalse(is_private_ticket(self.guild, SUPPORT))

	async def test_records_go_after_90_days(self) :
		kind = self.type()
		old, thread = await self.open(kind)
		await Tickets.close(old, thread, None, None)
		recent, thread = await self.open(kind)
		await Tickets.close(recent, thread, None, None)
		still_open, _ = await self.open(kind)
		self.rows.update(old.id, closed_at=NOW - timedelta(days=91))
		self.rows.update(recent.id, closed_at=NOW - timedelta(days=89))
		self.rows.update(still_open.id, opened_at=NOW - timedelta(days=400))
		purge = next(purge for purge in RetentionPolicy.registered() if purge.name == "tickets")
		self.assertEqual((purge.days, purge.run(purge.days)), (90, 1))
		self.assertEqual([ticket.id for ticket in self.rows_of()], [recent.id, still_open.id])

	def test_no_column_for_what_was_said(self) :
		columns = {column.name for column in Row.__table__.columns}
		self.assertEqual(columns & {"content", "message", "answers", "form", "transcript", "html"}, set())

	async def test_what_was_said_isnt_stored_while_transcripts_wait_for_approval(self) :
		ticket, thread = await self.open()
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.drain()
		with self.rows.createsession() as session :
			self.assertEqual(session.scalar(text("SELECT count(*) FROM ticket_transcripts")), 0)

	async def test_module_off(self) :
		kind = self.type()
		ticket, thread = await self.open(kind)
		with patch.object(Modules, "is_enabled", return_value=False) :
			self.assertIn("module is off", (await self.click_ticket("close", ticket, MEMBER)).answer)
			with self.assertRaises(Refused) :
				await Tickets.open_ticket(self.by(MEMBER_2), kind.id)


if __name__ == "__main__" :
	unittest.main()
