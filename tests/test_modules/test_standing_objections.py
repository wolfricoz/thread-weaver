"""Tests for /dev standing: member standing that is off for someone who objected to it, on the test database."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from discord import app_commands
from sqlalchemy.exc import OperationalError

from database.database import create_bot_database

create_bot_database()  # importing modules.Dev reads the staff table

from classes.gdpr import Registry, Sources  # noqa: E402, F401 (Sources registers what is stored)
from classes.standing import Gdpr as StandingGdpr, Levels  # noqa: E402
from database.transactions.StandingTransactions import StandingTransactions  # noqa: E402
from modules.Dev import Dev  # noqa: E402
from modules.Info import InfoCommands  # noqa: E402
from tests.test_modules.test_standing_display import CommandCase  # noqa: E402
from tests.test_modules.test_standing_signals import MEMBER, SOMEONE, StandingCase  # noqa: E402
from views.moderation import StandingBlock  # noqa: E402

TITLE = "Your objection to member standing"
OWNER_ID = 4242


class TestOff(StandingCase) :

	async def test_nothing_is_worked_out_or_asked(self) :
		StandingTransactions().switch_off(MEMBER)
		with patch.object(Levels, "work_out") as work, patch.object(Levels, "bans_of") as bans, self.assertRaises(Levels.Objected) :
			await Levels.standing_of(self.guild, MEMBER)
		work.assert_not_called()
		bans.assert_not_called()

	async def test_only_for_them_and_until_it_is_back_on(self) :
		StandingTransactions().switch_off(MEMBER)
		self.assertIsNotNone(await Levels.standing_of(self.guild, SOMEONE))
		StandingTransactions().switch_on(MEMBER)
		self.assertIsNotNone(await Levels.standing_of(self.guild, MEMBER))

	def test_twice_keeps_the_first_date(self) :
		self.assertTrue(StandingTransactions().switch_off(MEMBER))
		first, = StandingTransactions().all()
		self.assertFalse(StandingTransactions().switch_off(MEMBER))
		self.assertEqual([row.since for row in StandingTransactions().all()], [first.since])
		self.assertTrue(StandingTransactions().switch_on(MEMBER))
		self.assertFalse(StandingTransactions().switch_on(MEMBER))


class TestStaff(CommandCase) :

	async def test_staff_see_that_they_objected_and_nothing_else(self) :
		self.case()
		StandingTransactions().switch_off(MEMBER)
		for text in await self.everywhere(self.mod, self.member) :
			self.assertIn(StandingBlock.OBJECTED, text)
			for part in ("level", "**Why:**", "Account age", "Automod hits") :
				self.assertNotIn(part, text.split("### Member standing")[1].split("###")[0])

	async def test_people_without_access_dont_see_that(self) :
		self.case()
		StandingTransactions().switch_off(MEMBER)
		for viewer in (self.plain, self.member) :
			text = await self.show(viewer, InfoCommands.userinfo, self.member)
			self.assertNotIn("standing", text.lower())

	async def test_if_that_cant_be_read_no_level_is_shown(self) :
		broken = OperationalError("SELECT", {}, Exception("down"))
		with patch.object(StandingTransactions, "is_off", side_effect=broken), self.assertLogs(level="ERROR") :
			text = await self.show(self.mod, InfoCommands.userinfo, self.member)
		self.assertIn("couldn't be read right now", text)
		self.assertNotIn("(level", text)


class TestGdpr(StandingCase) :

	async def test_their_data_says_so_and_a_removal_leaves_it(self) :
		self.case()
		StandingTransactions().switch_off(MEMBER)
		client = SimpleNamespace(guilds=[self.guild])
		self.assertEqual(await StandingGdpr._standing(client, MEMBER), [])
		section = next(section for section in Registry.collect(MEMBER) if section.source.title == TITLE)
		self.assertIn("off for you on every server", section.records[0].text)
		self.assertFalse(section.to_erase)
		Registry.erase(MEMBER)
		self.assertTrue(StandingTransactions().is_off(MEMBER))
		self.assertFalse(next(section for section in Registry.collect(SOMEONE) if section.source.title == TITLE).records)


class TestCommand(StandingCase) :

	async def run_command(self, command, *args) -> str :
		with patch("modules.Dev.send_response", new=AsyncMock()) as answer :
			await command.callback(Dev(MagicMock()), SimpleNamespace(user=SimpleNamespace(id=OWNER_ID)), *args)
		self.assertTrue(answer.await_args.kwargs["ephemeral"])
		return answer.await_args.args[1]

	async def test_off_list_and_on(self) :
		self.assertIn("isn't off for anyone", await self.run_command(Dev.standing_list))
		self.assertIn("now off", await self.run_command(Dev.standing_off, self.member))
		self.assertIn("already off", await self.run_command(Dev.standing_off, self.member))
		self.assertIn(f"`{MEMBER}`", await self.run_command(Dev.standing_list))
		self.assertIn("back on", await self.run_command(Dev.standing_on, self.member))
		self.assertIn("isn't off", await self.run_command(Dev.standing_on, self.member))

	async def test_only_the_bot_owner(self) :
		with patch.dict(os.environ, {"OWNER" : str(OWNER_ID)}) :
			for command in (Dev.standing_off, Dev.standing_on, Dev.standing_list) :
				self.assertIsInstance(command, app_commands.Command)
				check, = command.checks
				self.assertTrue(check(SimpleNamespace(user=SimpleNamespace(id=OWNER_ID))))
				self.assertFalse(check(SimpleNamespace(user=SimpleNamespace(id=OWNER_ID + 1))))


if __name__ == "__main__" :
	unittest.main()
