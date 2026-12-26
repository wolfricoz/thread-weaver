"""Tests for modmail (classes/tickets/Modmail.py, listeners/ModmailDMs.py, /modmail and /reply, overhaul item 07-8).

The server is TicketCase from test_ticket_panels.py; what goes to a member's DMs lands in self.dms. A second server only
has what the list of servers needs.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.automation.common import Refused
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.tickets import Modmail, Panels, Tickets
from database.transactions.ModmailTransactions import ModmailTransactions
from database.transactions.TicketTransactions import TicketTransactions
from listeners.ModmailDMs import ModmailDMs
from modules.Modmail import ModmailCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_ticket_panels import (ADMIN, BOT, GUILD, HELPER, HELPERS, LOBBY, MEMBER, MEMBER_2, OTHER_GUILD,
                                                   OWNER, STAFF_ROOM, SUPPORT, Click, http_error)
from tests.test_modules.test_tickets import NOW, LifecycleCase
from views.tickets import TicketControls
from views.tickets.ModmailControls import conversation_of, server_picker, ticket_button
from views.tickets.TicketPanel import render


class Attachment :
	"""A file that a member or staff sends."""

	def __init__(self, filename="cat.png", size=1000, broken=False) :
		self.filename, self.size, self.url = filename, size, f"https://cdn.example/{filename}"
		self.to_file = AsyncMock(side_effect=http_error(404) if broken else None, return_value=f"file {filename}")

	def is_spoiler(self) -> bool :
		return False


class ModmailCase(LifecycleCase) :

	def setUp(self) :
		super().setUp()
		Modmail.reset()
		# Saved, because changing a setting reads the server's settings again.
		ConfigData().add_key(GUILD, Modules.get(Modules.TICKETS).key, "ENABLED", overwrite=True)
		ConfigData().data[str(OTHER_GUILD)] = dict(ConfigData().data[str(GUILD)])
		self.addCleanup(ConfigData().data.pop, str(OTHER_GUILD), None)
		self.dms, self.closed_dms, self.messages = [], False, {}

		async def dm(user, content=None, **message) :
			if self.closed_dms :
				raise http_error(403, discord.Forbidden)
			self.dms.append((user.id, {"content" : content, **message}))

		async def remove_user(thread, user) :
			self.removed.append((thread.id, user.id))

		self.removed = []
		self.patch(patch.object(discord.Member, "send", dm))
		self.patch(patch.object(discord.User, "send", dm))
		self.patch(patch.object(discord.Thread, "remove_user", remove_user))
		self.patch(patch.object(discord.Guild, "chunked", True))
		self.other = MagicMock(id=OTHER_GUILD, chunked=True)
		self.other.name = "Chess club"
		self.other.get_member.return_value = None
		self.bot = SimpleNamespace(user=SimpleNamespace(id=BOT), get_guild={GUILD : self.guild, OTHER_GUILD : self.other}.get)

	def on(self, **options) :
		return Modmail.set_up(self.by(), self.role(HELPERS), self.channel(SUPPORT), options.get("anonymous"))

	def on_other_server(self, joined=True) :
		"""The other server has modmail too."""
		TicketTransactions().add_type(OTHER_GUILD, panel_id=None, name="Contact staff", emoji=None, staff_role_id=1,
		                              mode="thread", parent_id=1, contact=True)
		self.other.get_member.return_value = self.by(MEMBER) if joined else None

	def message(self, content="Hello", user=MEMBER, reply_to=None, attachments=(), stickers=(), bot=False) :
		message = MagicMock(id=5000 + len(self.messages), guild=None, content=content, attachments=list(attachments),
		                    stickers=list(stickers), created_at=NOW, add_reaction=AsyncMock())
		message.author = discord.User(state=self.server.state, data={
			"id" : user, "username" : f"user{user}", "discriminator" : "0", "avatar" : None, "bot" : bot})
		message.is_system.return_value = False
		message.reference = None
		if reply_to is not None :
			resolved = MagicMock(spec=discord.Message, components=reply_to, author=SimpleNamespace(id=BOT))
			message.reference = SimpleNamespace(resolved=resolved)
		self.messages[message.id] = message
		return message

	async def write(self, content="Hello", **options) :
		"""The member sends the bot a DM."""
		message = self.message(content, **options)
		await ModmailDMs(self.bot).on_message(message)
		await self.drain()
		return message

	async def talk(self) :
		"""An open conversation; returns its record and thread."""
		if Modmail.contact_type(GUILD) is None :
			self.on()
		await self.write()
		ticket = self.rows_of()[-1]
		return ticket, self.threads[ticket.thread_id]

	def told(self) -> str :
		"""What the bot said to members."""
		return "\n".join(message["content"] or "" for _, message in self.dms)

	def relayed(self) -> list[str] :
		"""What was passed on to staff."""
		return [message["embed"].description for _, message in self.sent
		        if message.get("embed") and (message["embed"].author.name or "").startswith("Member:")]

	async def in_dm(self, view, label=None, user=MEMBER, values=None) -> Click :
		"""The member uses a button or list in their DMs, after a restart."""
		author = self.message(user=user).author
		channel = SimpleNamespace(fetch_message=AsyncMock(side_effect=lambda message_id : self.messages[message_id]))
		with patch.object(discord.User, "dm_channel", channel) :
			custom_id = view.children[0].item.custom_id
			rows = [discord.components._component_factory(row) for row in view.to_components()]
			return await self.dispatch(custom_id, rows, author, guild=None, client=self.bot,
			                           data={"values" : values} if values else None, kind=3 if values else 2)


class TestOpening(ModmailCase) :

	async def test_a_dm_reaches_the_staff_of_the_only_server(self) :
		self.on()
		message = await self.write("I need [help](https://evil.example) @everyone")
		ticket, = self.rows_of()
		self.assertEqual((ticket.source, ticket.opener_id, ticket.closed_at), ("modmail", MEMBER, None))
		created, = self.created
		self.assertEqual((created["type"], created["invitable"]), (discord.ChannelType.private_thread, False))
		self.assertEqual(self.added, [], "the member stays out of the thread")
		header, relayed = (sent for _, sent in self.sent)
		self.assertEqual(header["allowed_mentions"].to_dict(), {"parse" : [], "roles" : [HELPERS]})
		self.assertNotIn(f"<@{MEMBER}>", header["content"])
		self.assertIn(f"`{MEMBER}`", header["content"])
		self.assertEqual([item.item.label for item in header["view"].children], ["Reply", "Claim", "Close"])
		self.assertEqual(relayed["allowed_mentions"].to_dict(), {"parse" : []})
		self.assertIsNone(relayed.get("content"))
		self.assertEqual(relayed["embed"].author.name, "Member: user5")
		self.assertNotIn("](", relayed["embed"].description)
		message.add_reaction.assert_awaited_once_with("✅")

	async def test_the_notice_comes_first_and_is_true(self) :
		self.on()
		await self.write()
		user_id, notice = self.dms[0]
		self.assertEqual(user_id, MEMBER)
		for part in ("Bookclub", "**Helpers**", "I don't store what is written", "90 days after it ends",
		             "their copy doesn't change") :
			self.assertIn(part, notice["content"])
		self.assertNotIn("transcript", notice["content"].lower())
		self.assertLessEqual(len(notice["content"]), 2000)

	async def test_the_next_message_goes_to_the_same_thread(self) :
		_, thread = await self.talk()
		await self.write("And another thing")
		self.assertEqual((len(self.created), self.relayed()), (1, ["Hello", "And another thing"]))
		self.assertEqual({channel_id for channel_id, _ in self.sent}, {thread.id})

	async def test_dms_that_cant_arrive(self) :
		self.on()
		self.closed_dms = True
		await self.write()
		self.assertEqual((self.rows_of(), self.threads, self.sent), ([], {}, []))

	async def test_no_server_takes_modmail(self) :
		for _ in range(3) :
			await self.write()
		self.assertEqual(self.told().count("None of the servers"), 1)
		self.assertNotIn("Bookclub", self.told())

	async def test_module_off(self) :
		self.on()
		with patch.object(Modules, "is_enabled", return_value=False) :
			await self.write()
		self.assertIn("None of the servers", self.told())
		self.assertEqual(self.created, [])

	async def test_bots_and_system_messages(self) :
		self.on()
		await self.write(bot=True)
		message = self.message()
		message.is_system.return_value = True
		Modmail.on_dm(self.bot, message)
		self.assertTrue(Queue().empty())
		message = self.message()
		message.guild = self.guild
		await ModmailDMs(self.bot).on_message(message)
		self.assertTrue(Queue().empty(), "what is written on a server is none of its business")

	async def test_the_contact_staff_button(self) :
		panel = self.panel()
		kind = Panels.edit_type(self.by(), self.on(), panel=panel)
		Panels.set_form(self.by(), kind, ["What is it about?"])
		view = render(self.guild, panel, [self.rows.type(kind.id)])["view"]
		click = await self.press(view, "Contact staff", MEMBER)
		click.modal.fields[0]._value = "A complaint"
		sent = Click(self.guild, self.by(MEMBER))
		await click.modal.on_submit(sent)
		await self.drain()
		self.assertIn("I sent you a direct message", sent.answer)
		self.assertEqual(self.sent[0][1]["embed"].fields[0].value, "A complaint")
		again = await self.press(view, "Contact staff", MEMBER)
		self.assertIn("already talking", again.answer)
		self.closed_dms = True
		other = await self.press(view, "Contact staff", MEMBER_2)
		other.modal.fields[0]._value = "Hi"
		sent = Click(self.guild, self.by(MEMBER_2))
		await other.modal.on_submit(sent)
		await self.drain()
		self.assertIn("can't send you direct messages", sent.answer)
		self.assertEqual(len(self.rows_of()), 1)

	async def test_two_at_once(self) :
		kind = self.on()
		results = await asyncio.gather(*(Tickets.open_ticket(self.by(MEMBER), kind.id) for _ in range(3)),
		                               return_exceptions=True)
		self.assertEqual(sum(isinstance(result, Refused) for result in results), 2)
		self.assertEqual(len(self.created), 1)


class TestServers(ModmailCase) :

	async def test_the_member_picks_a_server(self) :
		self.on()
		self.on_other_server()
		await self.write("For the book club")
		self.assertEqual((self.created, self.rows_of()), ([], []))
		view = self.dms[0][1]["view"]
		self.assertEqual([option.label for option in view.children[0].item.options], ["Bookclub", "Chess club"])
		click = await self.in_dm(view, values=[str(GUILD)])
		self.assertIsNone(click.edited["view"])
		self.assertEqual(self.relayed(), ["For the book club"])
		await self.in_dm(view, values=[str(GUILD)])
		self.assertEqual(self.relayed(), ["For the book club"], "not twice")

	async def test_only_servers_they_are_in(self) :
		self.on()
		self.on_other_server(joined=False)
		await self.write()
		self.assertNotIn("Chess club", self.told())
		self.assertEqual(self.relayed(), ["Hello"], "so there is one left, which needs no list")

	async def test_a_server_that_isnt_on_their_list(self) :
		"""The list comes back from Discord, where a changed client can send any server id."""
		self.on()
		self.on_other_server(joined=False)
		message = self.message()
		click = await self.in_dm(server_picker(message.id, [self.other]), values=[str(OTHER_GUILD)])
		self.assertIn("wasn't delivered", self.told() + click.answer)
		click = await self.in_dm(server_picker(self.message(user=MEMBER_2).id, [self.guild]), values=[str(GUILD)])
		self.assertEqual(self.relayed(), [], "someone else's message")

	async def test_a_server_that_doesnt_know_all_its_members_yet(self) :
		self.on()
		self.on_other_server(joined=False)
		self.other.chunked = False
		self.other.fetch_member = AsyncMock(side_effect=http_error(404, discord.NotFound))
		await self.write()
		self.assertNotIn("Chess club", self.told())
		self.other.fetch_member.assert_awaited_once_with(MEMBER)

	async def test_two_conversations(self) :
		ticket, thread = await self.talk()
		self.on_other_server()
		elsewhere = TicketTransactions().open(OTHER_GUILD, Modmail.contact_type(OTHER_GUILD).id, MEMBER, "modmail")
		TicketTransactions().update(elsewhere.id, thread_id=1)
		await self.write("Which one?")
		self.assertIn("Which conversation", self.told())
		self.assertEqual(self.relayed(), ["Hello"])
		rows = [discord.components._component_factory(row) for row in ticket_button("end", ticket.id).to_components()]
		await self.write("This one", reply_to=rows)
		self.assertEqual(self.relayed(), ["Hello", "This one"])
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.write("Too late", reply_to=rows)
		self.assertIn("The conversation you replied to has ended", self.told())
		self.assertEqual(len(self.relayed()), 2, "never to another server than the one they meant")

	def test_conversation_of(self) :
		self.assertIsNone(conversation_of(None))
		self.assertIsNone(conversation_of(SimpleNamespace(components=[])))


class TestRelaying(ModmailCase) :

	async def test_files_within_the_limit(self) :
		await self.talk()
		small, big, gone = Attachment(), Attachment("film.mp4", size=9 * 1024 ** 2), Attachment("gone.txt", broken=True)
		await self.write("", attachments=[small, big, gone], stickers=[SimpleNamespace(name="Wave")])
		sent = self.sent[-1][1]
		self.assertEqual(sent["files"], ["file cat.png"])
		big.to_file.assert_not_awaited()
		for part in ("https://cdn.example/film.mp4", "https://cdn.example/gone.txt", "Sticker: Wave") :
			self.assertIn(part, sent["embed"].description)

	async def test_the_limit_is_for_all_files_together(self) :
		await self.talk()
		files = [Attachment(f"{n}.png", size=5 * 1024 ** 2) for n in range(3)]
		await self.write("", attachments=files)
		self.assertEqual(self.sent[-1][1]["files"], ["file 0.png"])

	async def test_nothing_to_pass_on(self) :
		await self.talk()
		message = await self.write("")
		self.assertIn("only pass on text", self.told())
		message.add_reaction.assert_not_awaited()

	async def test_too_many_messages(self) :
		await self.talk()
		for _ in range(15) :
			await self.write("spam")
		self.assertEqual((len(self.relayed()), self.told().count("too fast")), (10, 1))
		await self.write("someone else", user=MEMBER_2)
		self.assertEqual(len(self.relayed()), 11)

	async def test_when_discord_refuses(self) :
		await self.talk()
		self.fails["send"] = http_error(500)
		message = await self.write("my secret")
		self.assertIn("wasn't delivered", self.told())
		message.add_reaction.assert_not_awaited()

	async def test_what_a_member_wrote_is_never_logged(self) :
		await self.talk()
		with self.assertLogs(level="DEBUG") as logs, patch.object(Modmail, "find_thread", side_effect=RuntimeError("no")) :
			await self.write("my secret")
		self.assertNotIn("my secret", "\n".join(logs.output))
		self.assertIn("Something went wrong", self.told())
		self.assertNotIn("my secret", self.logged())

	async def test_a_thread_that_was_deleted(self) :
		ticket, thread = await self.talk()
		self.gone(thread)
		await self.write()
		self.assertIn("removed this conversation", self.told())
		await self.write("Again")
		self.assertEqual((len(self.rows_of()), self.relayed()[-1]), (2, "Again"))

	async def test_a_member_who_left(self) :
		ticket, _ = await self.talk()
		self.guild._remove_member(self.by(MEMBER))
		await self.write("I'm out")
		self.assertIn("no longer on **Bookclub**", self.told())
		self.assertEqual(self.relayed(), ["Hello"])
		with self.assertRaisesRegex(Refused, "left the server") :
			await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "Bye")

	async def test_a_quiet_conversation(self) :
		ticket, thread = await self.talk()
		self.quiet(ticket, days=2)
		sent = len(self.sent)
		Tickets.check_quiet(self.guild)
		await self.drain()
		self.assertEqual(len(self.sent), sent, "the question goes to the member, not to staff")
		ask = self.dms[-1][1]
		self.assertIn("closes in 24 hours", ask["content"])
		self.assertIn("has ended", (await self.in_dm(ask["view"], user=MEMBER_2)).answer)
		self.assertIsNone((await self.in_dm(ask["view"])).edited["view"])
		self.assertEqual(self.rows.get(ticket.id).nudge_stage, 0)
		self.quiet(ticket, days=2)
		await self.write("Still here")
		self.assertEqual(Tickets.check_quiet(self.guild), 0)
		self.quiet(ticket, days=2)
		self.closed_dms = True
		Tickets.check_quiet(self.guild)
		await self.drain()
		self.assertIn("couldn't reach the member", self.sent[-1][1]["content"])


class TestReplies(ModmailCase) :

	async def test_reply(self) :
		ticket, thread = await self.talk()
		command = self.command(ModmailCommands, "reply", HELPER, channel=thread, channel_id=thread.id)
		self.assertIn("was sent", (await command("Hi @everyone", Attachment("rules.pdf"))).answer)
		user_id, reply = self.dms[-1]
		self.assertEqual((user_id, reply["embed"].author.name, reply["embed"].description, reply["files"]),
		                 (MEMBER, "user4 · Helpers", "Hi @everyone", ["file rules.pdf"]))
		self.assertEqual(reply["embed"].footer.text, "Staff of Bookclub")
		self.assertEqual(reply["allowed_mentions"].to_dict(), {"parse" : []})
		shown = self.sent[-1][1]
		self.assertEqual((shown["embed"].author.name, shown["allowed_mentions"].to_dict()),
		                 ("Sent to the member by user4", {"parse" : []}))
		rows = [discord.components._component_factory(row) for row in reply["view"].to_components()]
		self.assertEqual(conversation_of(SimpleNamespace(components=rows)), ticket.id)

	async def test_the_reply_button(self) :
		ticket, thread = await self.talk()
		click = await self.press(TicketControls.controls(ticket), "Reply", HELPER, channel=thread)
		click.modal.text._value = "From the button"
		sent = Click(self.guild, self.by(HELPER))
		await click.modal.on_submit(sent)
		await self.drain()
		self.assertEqual(self.dms[-1][1]["embed"].description, "From the button")

	async def test_anonymous(self) :
		self.on(anonymous=True)
		ticket, thread = await self.talk()
		await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "Hi")
		await Tickets.close(ticket, thread, self.by(HELPER), "Done")
		for _, message in self.dms :
			said = f"{message['content']} {message['embed'].to_dict() if 'embed' in message else ''}"
			self.assertNotIn("user4", said)
			self.assertNotIn(f"<@{HELPER}>", said)
		self.assertEqual(self.dms[1][1]["embed"].author.name, "Staff of Bookclub")
		self.assertIn("by user4", self.sent[-2][1]["embed"].author.name, "staff do see who it was")

	async def test_internal_notes_never_reach_the_member(self) :
		"""Whatever staff write in the thread, only /reply and the Reply button send something."""
		ticket, thread = await self.talk()
		before = len(self.dms)
		note = MagicMock(channel=thread, guild=self.guild, content="This one is trouble", created_at=NOW, attachments=[])
		note.author, note.is_system.return_value = self.by(HELPER), False
		await ModmailDMs(self.bot).on_message(note)
		Tickets.on_message(note)
		await self.drain()
		await Tickets.claim_by(ticket.id, self.guild, self.by(HELPER))
		await Tickets.unclaim_by(ticket.id, self.guild, self.by(HELPER))
		self.assertEqual(len(self.dms), before)

	async def test_a_reply_that_fails_tells_staff(self) :
		ticket, thread = await self.talk()
		self.closed_dms = True
		with self.assertLogs(level="DEBUG") as logs :
			answer = (await self.command(ModmailCommands, "reply", HELPER, channel=thread, channel_id=thread.id)("my text")).answer
		self.assertIn("wasn't delivered", answer)
		self.assertIn("my text", answer, "so it isn't lost")
		self.assertIn("didn't reach the member", self.sent[-1][1]["content"])
		self.assertNotIn("my text", self.sent[-1][1]["content"] + "\n".join(logs.output))

	async def test_sent_but_not_shown(self) :
		ticket, _ = await self.talk()
		self.fails["send"] = http_error(500)
		self.assertIn("was sent, but", await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "Hi"))

	async def test_who_may_reply_and_where(self) :
		ticket, thread = await self.talk()
		reply = lambda user, channel : self.command(ModmailCommands, "reply", user, channel=channel, channel_id=channel.id)("x")
		self.assertIn("Only staff", (await reply(MEMBER_2, thread)).answer)
		self.assertIn("Use this in a ticket", (await reply(HELPER, self.channel(LOBBY))).answer)
		normal, other = await self.open()
		self.assertIn("only for modmail", (await reply(HELPER, other)).answer)
		with self.assertRaisesRegex(Refused, "too big") :
			await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "x", Attachment(size=9 * 1024 ** 2))
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		self.assertIn("already closed", (await reply(HELPER, thread)).answer)

	async def test_nobody_answers_themselves(self) :
		"""Or a member with the staff role could post as staff in their own conversation."""
		self.on()
		await self.write(user=HELPER)
		ticket, = self.rows_of()
		with self.assertRaisesRegex(Refused, "your own ticket") :
			await Modmail.reply_by(ticket.id, self.guild, self.by(HELPER), "Hi")

	async def test_the_member_stays_out_of_the_thread(self) :
		ticket, thread = await self.talk()
		join = lambda user_id : ModmailDMs(self.bot).on_thread_member_join(SimpleNamespace(id=user_id, thread=thread))
		await join(HELPER)
		self.assertEqual(self.removed, [])
		await join(MEMBER)
		self.assertEqual(self.removed, [(thread.id, MEMBER)])
		self.assertIn("I removed them", self.sent[-1][1]["content"])
		_, normal = await self.open()
		await Modmail.on_thread_join(normal, MEMBER)
		self.assertEqual(len(self.removed), 1, "in a normal ticket the member belongs in the thread")


class TestClosing(ModmailCase) :

	async def test_closed_by_staff(self) :
		ticket, thread = await self.talk()
		await Tickets.close(ticket, thread, self.by(HELPER), "Solved")
		self.assertIn("**Bookclub** was closed", self.told())
		self.assertIn("Solved", self.told())
		self.assertTrue(thread.archived and thread.locked)
		await self.write("One more thing")
		self.assertEqual(len(self.rows_of()), 2)

	async def test_ended_by_the_member(self) :
		ticket, thread = await self.talk()
		view = self.dms[0][1]["view"]
		self.assertIn("has ended", (await self.in_dm(view, user=MEMBER_2)).answer, "not by someone else")
		self.assertIsNone(self.rows.get(ticket.id).closed_at)
		self.assertIn("You ended", (await self.in_dm(view)).answer)
		self.assertTrue(thread.archived)
		self.assertIn("closed by the member", self.sent[-1][1]["content"])
		self.assertIn("has ended", (await self.in_dm(view)).answer)

	async def test_reopen(self) :
		ticket, thread = await self.talk()
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))
		self.assertIn("opened your conversation again", self.told())
		await self.write("Thanks")
		self.assertEqual((len(self.rows_of()), self.relayed()[-1]), (1, "Thanks"))


class TestBlocks(ModmailCase) :

	async def block(self, user=MEMBER, by=HELPER) :
		member = self.by(user)
		return await self.command(ModmailCommands, "block", by)(member, "Insults")

	async def test_a_block_stops_new_conversations(self) :
		self.on()
		self.assertIn("Blocked", (await self.block()).answer)
		self.assertEqual(self.dms, [], "the member isn't told")
		await self.write()
		self.assertEqual((self.created, self.rows_of(), self.sent), ([], [], []))
		self.assertNotIn("Insults", self.told())
		with self.assertRaisesRegex(Refused, "can't send messages") :
			await Tickets.open_ticket(self.by(MEMBER), Modmail.contact_type(GUILD).id)
		self.assertEqual(self.rows_of(), [])

	async def test_a_block_stops_an_open_conversation(self) :
		ticket, _ = await self.talk()
		await self.block()
		sent = len(self.sent)
		message = await self.write("Still me")
		self.assertEqual((len(self.sent), self.relayed()), (sent, ["Hello"]))
		self.assertIn("wasn't delivered", self.told())
		self.assertNotIn("Insults", self.told())
		message.add_reaction.assert_not_awaited()
		await Tickets.close(self.rows.get(ticket.id), self.threads[ticket.thread_id], self.by(HELPER), None)
		with self.assertRaisesRegex(Refused, "/modmail unblock") :
			await Tickets.reopen_by(ticket.id, self.guild, self.by(HELPER))

	async def test_a_blocked_server_isnt_on_the_list(self) :
		self.on()
		self.on_other_server()
		ModmailTransactions().block(OTHER_GUILD, MEMBER, "x", 1)
		await self.write()
		self.assertEqual(self.relayed(), ["Hello"])
		self.assertNotIn("Chess club", self.told())

	async def test_block_list_and_unblock(self) :
		self.on()
		await self.block()
		self.assertIn("already blocked", (await self.block()).answer)
		self.assertIn("other than yourself", (await self.block(user=HELPER)).answer)
		self.assertIn("Insults", (await self.command(ModmailCommands, "blocks", HELPER)()).answer)
		self.assertNotIn("Insults", self.logged())
		self.assertIn("can use modmail again", (await self.command(ModmailCommands, "unblock", HELPER)(self.by(MEMBER))).answer)
		self.assertIn("isn't blocked", (await self.command(ModmailCommands, "unblock", HELPER)(self.by(MEMBER))).answer)
		self.assertIn("Nobody is blocked", (await self.command(ModmailCommands, "blocks", HELPER)()).answer)
		await self.write()
		self.assertEqual(self.relayed(), ["Hello"])

	async def test_only_staff_block(self) :
		self.on()
		for name, args in (("block", (self.by(MEMBER_2), "x")), ("unblock", (self.by(MEMBER_2),)), ("blocks", ())) :
			self.assertIn("Only staff", (await self.command(ModmailCommands, name, MEMBER)(*args)).answer)
		self.assertEqual(ModmailTransactions().blocks(GUILD), [])


class TestSetup(ModmailCase) :

	def run_command(self, name, user=OWNER) :
		return self.command(ModmailCommands, name, user)

	async def test_setup_change_and_off(self) :
		setup = self.run_command("setup_")
		self.assertIn("Pick a staff role and a channel", (await setup()).answer)
		answer = (await setup(self.role(HELPERS), self.channel(SUPPORT))).answer
		self.assertIn("Modmail is on", answer)
		self.assertIn("the name and top role", answer)
		self.assertIn("only \"Staff of\"", (await setup(anonymous=True)).answer)
		self.assertTrue(Modmail.is_anonymous(GUILD))
		self.assertIn("Pick something to change", (await setup()).answer)
		panel = self.panel()
		self.assertIn("isn't posted yet", (await setup(panel=str(panel.id))).answer)
		kind = Modmail.contact_type(GUILD)
		self.assertEqual((kind.panel_id, kind.mode, kind.name), (panel.id, "thread", "Contact staff"))
		self.assertIn("Modmail is off", (await self.run_command("off")()).answer)
		self.assertIn("already off", (await self.run_command("off")()).answer)
		self.assertIsNone(Modmail.contact_type(GUILD))

	async def test_off_with_open_conversations(self) :
		await self.talk()
		self.assertIn("1 open ticket", (await self.run_command("off")()).answer)

	async def test_a_channel_staff_cant_see(self) :
		answer = (await self.run_command("setup_")(self.role(24), self.channel(STAFF_ROOM))).answer
		self.assertIn("needs **View Channel**", answer)
		self.assertIsNone(Modmail.contact_type(GUILD))

	def test_the_setting_and_the_commands(self) :
		self.assertEqual(ConfigMapping.MODMAIL_ANONYMOUS, "MODMAIL_ANONYMOUS")
		for command in ModmailCommands(None).walk_app_commands() :
			self.assertLessEqual(len(command.description), 100)
			for parameter in getattr(command, "parameters", []) :
				self.assertLessEqual(len(parameter.description), 100)


if __name__ == "__main__" :
	unittest.main()
