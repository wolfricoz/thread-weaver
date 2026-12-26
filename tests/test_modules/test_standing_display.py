"""Tests for where staff see member standing (views/moderation/StandingBlock.py, overhaul item 15-4): in every decided
place for staff with access to cases, nowhere for anyone else, never about themselves, and nowhere at all before the
review is approved.
"""
import glob
import os
import re
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from sqlalchemy.exc import OperationalError

from classes.banwatch import BOT_ID
from classes.gdpr import Pending
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.standing import Levels
from database.transactions.StaffScopeTransactions import StaffScopeTransactions
from modules.Info import InfoCommands
from modules.Moderation import ModerationCommands
from modules.Standing import StandingCommands
from resources.configs.ConfigMapping import ConfigMapping, docs
from tests.test_modules.test_modmail import ModmailCase
from tests.test_modules.test_standing_signals import GUILD, MEMBER, MOD, PLAIN, StandingCase
from tests.test_modules.test_ticket_panels import FORUM, GUILD as TICKET_GUILD, HELPER, MEMBER as OPENER, OWNER as TICKET_OWNER
from views.moderation import StandingBlock
from views.tickets import TicketControls
from views.utility import InfoLayouts

TITLE = "Member standing"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def text_of(layout) -> str :
	return "\n".join(item.content for item in layout.walk_children() if isinstance(item, discord.ui.TextDisplay))


class CommandCase(StandingCase) :

	def setUp(self) :
		super().setUp()
		self.config[GUILD][Modules.get(Modules.UTILITY).key] = "ENABLED"
		self.mod = self.person(MOD, manage_messages=True)
		self.plain = self.person(PLAIN)
		for person in self.guild.people.values() :
			person.colour, person.created_at, person.premium_since = discord.Colour(0), datetime.now(timezone.utc), None
			person.display_avatar = SimpleNamespace(url="https://cdn.example/a.png")

	async def show(self, viewer, command, target) -> str :
		"""What this person sees. Fails if anyone else could see it."""
		sent = []

		async def send(view=None, *, ephemeral, allowed_mentions, **_) :
			assert ephemeral and allowed_mentions.to_dict() == {"parse" : []}
			sent.append(view)

		self.inter = SimpleNamespace(
			user=viewer, guild=self.guild, channel=SimpleNamespace(id=1), command=SimpleNamespace(qualified_name="x"),
			response=SimpleNamespace(send_message=AsyncMock(side_effect=send), defer=AsyncMock(), is_done=lambda : True),
			followup=SimpleNamespace(send=AsyncMock(side_effect=send)))
		await command.callback(command.binding or (InfoCommands if command is InfoCommands.userinfo else ModerationCommands)(None), self.inter, target)
		for call in self.inter.response.defer.call_args_list :
			self.assertTrue(call.kwargs["ephemeral"])
		view, = sent
		self.assertLess(view.content_length(), 4000)
		return text_of(view)

	async def everywhere(self, viewer, target) -> list[str] :
		return [await self.show(viewer, InfoCommands.userinfo, target), await self.show(viewer, ModerationCommands.history, target),
		        await self.show(viewer, ModerationCommands.view, 1)]


class TestCommands(CommandCase) :

	async def test_staff_see_it_in_every_place(self) :
		self.case()
		for text in await self.everywhere(self.mod, self.member) :
			self.assertIn(f"### {TITLE}: Watch (level 5 of 7)", text)
			for part in ("**Why:** 1 infraction points", "**Account age:** 1000 days", "**Time in this server:** 200 days",
			             "**Cases (last 90 days):** 1 (warn 1)", "**Automod hits (last 30 days):** 0", "Only for staff") :
				self.assertIn(part, text)

	async def test_nobody_else_sees_it(self) :
		self.case()
		for viewer, target in ((self.plain, self.member), (self.plain, self.plain), (self.member, self.member)) :
			with patch.object(Levels, "work_out") as work :
				self.assertNotIn(TITLE, await self.show(viewer, InfoCommands.userinfo, target))
			work.assert_not_called()
		self.assertNotIn(TITLE, await self.show(self.plain, InfoCommands.userinfo, None))

	async def test_staff_dont_see_their_own(self) :
		self.case(member_id=MOD)
		for text in await self.everywhere(self.mod, self.mod) :
			self.assertNotIn(TITLE, text)
		self.assertNotIn(TITLE, await self.show(self.mod, InfoCommands.userinfo, None))

	async def test_a_staff_group_needs_the_scope(self) :
		self.mod.roles = [SimpleNamespace(id=77)]
		StaffScopeTransactions().set_role(GUILD, 77, "moderator", commands="cases.warn", channels=None)
		self.assertNotIn(TITLE, await self.show(self.mod, InfoCommands.userinfo, self.member))

	async def test_not_while_the_moderation_module_is_off_nor_for_bots(self) :
		self.member.bot = True
		self.assertNotIn(TITLE, await self.show(self.mod, InfoCommands.userinfo, self.member))
		self.member.bot = False
		del self.config[GUILD][Modules.get(Modules.MODERATION).key]
		self.assertNotIn(TITLE, await self.show(self.mod, InfoCommands.userinfo, self.member))

	async def test_someone_who_left(self) :
		self.case()
		del self.guild.people[MEMBER]
		self.assertIn("**Time in this server:** not in this server", await self.show(self.mod, ModerationCommands.view, 1))

	async def test_when_it_cant_be_read_the_rest_still_shows(self) :
		self.case()
		broken = OperationalError(f"SELECT ... {MEMBER}", {}, Exception("down"))
		with patch.object(Levels, "work_out", side_effect=broken), self.assertLogs(level="ERROR") as logs :
			for text in await self.everywhere(self.mod, self.member) :
				self.assertIn("couldn't be read right now", text)
				self.assertIn(str(MEMBER) if "History" in text else "", text)
		self.assertNotIn(str(MEMBER), "".join(logs.output))

	async def test_the_pointer_to_banwatch(self) :
		for in_server, bans, pointer in ((True, 2, True), (True, 0, False), (True, None, False), (False, 2, False)) :
			with self.subTest(in_server=in_server, bans=bans), patch.object(Levels, "bans_of", return_value=bans) :
				if in_server :
					self.person(BOT_ID)
				else :
					self.guild.people.pop(BOT_ID, None)
				text = await self.show(self.mod, InfoCommands.userinfo, self.member)
				self.assertEqual("/lookup" in text, pointer)
				self.assertEqual("Bans known to Banwatch" in text, bans is not None)

	async def test_the_longest_screen_fits(self) :
		self.member.roles = [SimpleNamespace(id=n, mention=f"<@&{10 ** 18 + n}>", is_default=lambda : False) for n in range(60)]
		self.member.display_name = "*" * 32
		self.assertIn(TITLE, await self.show(self.mod, InfoCommands.userinfo, self.member))


class TestCommandsPending(CommandCase) :
	"""What Pending.py does: it can also take the feature back."""
	approved = False

	async def test_nothing_is_shown_or_worked_out(self) :
		self.case()
		with patch.object(Levels, "work_out") as work :
			for text in await self.everywhere(self.mod, self.member) :
				self.assertNotIn("standing", text.lower())
		work.assert_not_called()

	def test_the_texts_say_what_is_not_there_yet(self) :
		"""See classes/gdpr/Pending.py: what else has to change with an approval."""
		self.assertNotIn(Levels.FEATURE, Pending.PENDING)
		waits, notice = Levels.BANWATCH in Pending.PENDING, "isn't available yet"
		texts = {command.name : command.callback.__doc__ for command in StandingCommands.standing.commands}
		self.assertNotIn(notice, texts.pop("settings"))
		with open(os.path.join(ROOT, "docs/changelog.md"), encoding="utf-8") as file :
			about = re.split(r"\n- ", file.read())
		texts["changelog"] = next(part for part in about if part.startswith("**Banwatch in member standing.**"))
		self.assertNotIn(notice, next(part for part in about if part.startswith("**Member standing.**")))
		for key, text in docs.items() :
			if key.startswith("STANDING_") :
				texts[key] = text
		for name, text in texts.items() :
			if name in ("banwatch", "changelog", ConfigMapping.STANDING_BANWATCH) :
				self.assertEqual(notice in text, waits, name)
			else :
				self.assertNotIn(notice, text, name)


class TicketStandingCase(ModmailCase) :
	"""Tickets and modmail, approved. HELPER handles tickets but may not see cases; the owner may."""
	approved = True

	def setUp(self) :
		super().setUp()
		ConfigData().add_key(TICKET_GUILD, Modules.get(Modules.MODERATION).key, "ENABLED", overwrite=True)
		self.patch(patch("classes.gdpr.Pending.is_pending", return_value=not self.approved))

	def buttons(self) -> list[str] :
		return [item.item.label for item in self.sent[0][1]["view"].children]

	async def press_standing(self, ticket, thread, user) -> str :
		"""The private answer; Click fails if it were public."""
		sent = []

		async def send(text=None, *, ephemeral, allowed_mentions, view=None) :
			assert ephemeral and allowed_mentions.to_dict() == {"parse" : []}
			sent.append(text or text_of(view))

		await self.press(TicketControls.controls(ticket), "Standing", user, channel=thread, followup=SimpleNamespace(send=send),
		                 response=SimpleNamespace(is_done=lambda : False, send_message=send, defer=AsyncMock()))
		return "\n".join(sent)

	def posted(self) -> str :
		"""Everything the bot posted on the server or sent by DM."""
		return repr([message for _, message in self.sent + self.dms + self.edits])


class TestTickets(TicketStandingCase) :

	async def check(self, ticket, thread) :
		self.assertIn("Standing", self.buttons())
		answer = await self.press_standing(ticket, thread, TICKET_OWNER)
		self.assertIn(f"{TITLE}: Neutral (level 4 of 7)", answer)
		self.assertNotIn(f"<@{OPENER}>", answer)
		for user in (OPENER, HELPER) :
			with patch.object(Levels, "work_out") as work :
				refusal = await self.press_standing(ticket, thread, user)
			work.assert_not_called()
			self.assertIn("Only staff who can see members' cases", refusal)
			self.assertNotIn("level", refusal)
		for text in (TITLE, "level", "Account age") :
			self.assertNotIn(text, self.posted(), "the standing itself is never posted")

	async def test_a_ticket(self) :
		await self.check(*await self.open())

	async def test_a_public_ticket(self) :
		await self.check(*await self.open(self.type(channel=FORUM)))

	async def test_modmail(self) :
		await self.check(*await self.talk())

	async def test_staff_who_open_a_ticket_dont_see_their_own(self) :
		ticket, thread = await self.open(user=TICKET_OWNER)
		self.assertIn("not about themselves", await self.press_standing(ticket, thread, TICKET_OWNER))

	async def test_no_button_while_the_moderation_module_is_off(self) :
		ConfigData().add_key(TICKET_GUILD, Modules.get(Modules.MODERATION).key, "DISABLED", overwrite=True)
		await self.open()
		self.assertEqual(self.buttons(), ["Claim", "Close"])


class TestTicketsPending(TicketStandingCase) :
	"""What Pending.py does: it can also take the feature back."""
	approved = False

	async def test_no_button_and_an_old_one_does_nothing(self) :
		ticket, thread = await self.open()
		self.assertEqual(self.buttons(), ["Claim", "Close"])
		with patch.object(Levels, "available", return_value=True) :
			view = TicketControls.controls(ticket)
		with patch.object(TicketControls, "controls", return_value=view), patch.object(Levels, "work_out") as work :
			self.assertIn("isn't available yet", await self.press_standing(ticket, thread, TICKET_OWNER))
		work.assert_not_called()


class TestNothingActsOnIt(unittest.TestCase) :

	def test_only_these_files_know_about_standing(self) :
		"""Standing informs staff. Automod, escalation, tickets and the rest may never decide something with it."""
		users = set()
		for folder in ("api", "classes", "listeners", "modules", "tasks", "views") :
			for path in glob.glob(os.path.join(ROOT, folder, "**", "*.py"), recursive=True) :
				with open(path, encoding="utf-8") as file :
					text = file.read()
				if any(name in text for name in ("classes.standing", "StandingBlock", "BanWatch")) :
					users.add(os.path.relpath(path, ROOT).replace(os.sep, "/"))
		self.assertEqual({user for user in users if not user.startswith("classes/standing/")},
		                 {"classes/banwatch.py", "api/standing.py", "modules/Standing.py", "modules/Info.py", "modules/Moderation.py", "modules/Gdpr.py",
		                  "views/moderation/StandingBlock.py", "views/tickets/TicketControls.py"})


if __name__ == "__main__" :
	unittest.main()
