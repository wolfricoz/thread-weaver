"""Tests for switching ticket transcripts on: the terms that a server accepts, its period, and what members are told
(classes/tickets/TranscriptTerms.py, TranscriptSettings.py and views/tickets/TranscriptTermsView.py)."""
import unittest
from unittest.mock import patch

from sqlalchemy import select

from classes.automation.common import Refused
from classes.gdpr import Pending, Registry
from classes.kernel.ConfigData import ConfigData
from classes.permissions import ModuleChecks
from classes.setup import steps
from classes.tickets import Tickets, TranscriptRetention, TranscriptSettings, TranscriptTerms, Transcripts
from database.database import TranscriptServers
from database.transactions.TranscriptTransactions import TranscriptTransactions
from modules.Tickets import TicketCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_ticket_panels import ADMIN, Click, GUILD, HELPER, MEMBER, OWNER
from tests.test_modules.test_tickets import LifecycleCase
from tests.test_modules.test_transcript_retention import RetentionCase, save
from views.v2 import HelpLayout

YEAR = 365


class FreshCase(RetentionCase) :
	"""Approved, and nobody has switched anything on yet."""

	def setUp(self) :
		super().setUp()
		for key in (ConfigMapping.TRANSCRIPTS_ENABLED, ConfigMapping.TRANSCRIPT_DAYS) :
			ConfigData().remove_key(GUILD, key)
		with TranscriptTransactions().createsession() as session :
			session.delete(session.get(TranscriptServers, GUILD))
			session.commit()

	def on(self, period=2 * YEAR, user=ADMIN, version=TranscriptTerms.VERSION) -> str :
		return TranscriptSettings.switch_on(self.by(user), period, version)


class TestSwitch(FreshCase) :

	async def test_off_until_someone_accepts(self) :
		ticket, thread = await self.open()
		self.assertIn("I don't store what is written here", self.sent[0][1]["content"])
		self.on()
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		self.assertEqual((self.stored(), self.dms), ([], []), "its member was told that nothing is stored")
		self.assertTrue(TranscriptSettings.is_on(GUILD))

	async def test_every_part_is_needed(self) :
		self.on()
		self.assertTrue(TranscriptSettings.is_on(GUILD))
		for key in (ConfigMapping.TRANSCRIPTS_ENABLED, ConfigMapping.TRANSCRIPT_DAYS) :
			value = ConfigData().get_guild(GUILD)[key]
			ConfigData().remove_key(GUILD, key)
			self.assertFalse(TranscriptSettings.is_on(GUILD), key)
			ConfigData().add_key(GUILD, key, value, overwrite=True)
		with patch.object(TranscriptTerms, "VERSION", 2) :
			self.assertFalse(TranscriptSettings.is_on(GUILD))
		with patch.object(Pending, "is_pending", return_value=True) :
			self.assertFalse(TranscriptSettings.is_on(GUILD))
		self.assertTrue(TranscriptSettings.is_on(GUILD))

	def test_the_setting_alone_does_nothing(self) :
		"""Someone writes the config key without reading the terms."""
		ConfigData().add_key(GUILD, ConfigMapping.TRANSCRIPTS_ENABLED, "ENABLED", overwrite=True)
		ConfigData().add_key(GUILD, ConfigMapping.TRANSCRIPT_DAYS, "730", overwrite=True)
		self.assertFalse(TranscriptSettings.is_on(GUILD))

	def test_who_when_and_which_version(self) :
		self.on(user=ADMIN)
		row = TranscriptTransactions().server(GUILD)
		self.assertEqual((row.accepted_by, row.terms_version), (ADMIN, TranscriptTerms.VERSION))
		self.assertIsNotNone(row.accepted_at)
		self.assertIn("accepted the terms (version 1)", self.logged())
		mine = next(section for section in Registry.collect(ADMIN) if section.source.title == "Terms you accepted for a server")
		self.assertIn("version 1", mine.records[0].text)

	def test_refusals(self) :
		for options, why in (({"user" : HELPER}, "need Manage Server"), ({"period" : 5 * YEAR + 1}, "5 years at most"),
		                     ({"period" : 29}, "at least 30 days"), ({"version" : 0}, "Read them again")) :
			with self.subTest(options=options), self.assertRaisesRegex(Refused, why) :
				self.on(**options)
		with self.assertRaisesRegex(Refused, "off already") :
			TranscriptSettings.switch_off(self.by(ADMIN))
		self.assertIsNone(TranscriptTransactions().server(GUILD))
		self.assertFalse(TranscriptSettings.switched_on(GUILD))

	async def test_switching_off(self) :
		self.on()
		save(GUILD, 9)
		ticket, thread = await self.open()
		with self.assertRaisesRegex(Refused, "need Manage Server") :
			TranscriptSettings.switch_off(self.by(HELPER))
		self.assertIn("are off", (await self.command(TicketCommands, "transcripts_off", ADMIN)()).answer)
		await Tickets.close(ticket, thread, self.by(HELPER), None)
		await self.finish()
		self.assertEqual([row.ticket_number for row in self.stored()], [9], "what is there stays")

	async def test_switched_off_while_one_is_made(self) :
		self.on()
		fit = Transcripts.fit

		def off(*args) :
			ConfigData().add_key(GUILD, ConfigMapping.TRANSCRIPTS_ENABLED, "DISABLED", overwrite=True)
			return fit(*args)

		with patch.object(Transcripts, "fit", off) :
			await self.closed(self.message("Hi"))
		self.assertEqual((self.stored(), self.dms), ([], []))


class TestTerms(FreshCase) :

	def test_the_text_fits_and_is_plain(self) :
		self.assertLess(len(TranscriptTerms.TEXT), 2000)
		self.assertNotIn("Thread Weaver", TranscriptTerms.TEXT)

	async def press(self, view, name, user=ADMIN) -> Click :
		click = Click(self.guild, self.by(user))
		await getattr(view, name).callback(click)
		return click

	async def ask(self, user=ADMIN, stored=YEAR) -> Click :
		return await self.command(TicketCommands, "transcripts_on", user)(stored=stored)

	async def test_the_command_shows_them_first(self) :
		click = await self.ask()
		self.assertEqual(click.answer, TranscriptTerms.TEXT)
		self.assertFalse(TranscriptSettings.switched_on(GUILD), "nothing happens before the button")
		view, = click.views
		self.assertIn("Nothing was changed", (await self.press(view, "cancel")).edited["content"])
		self.assertFalse(TranscriptSettings.switched_on(GUILD))
		answer = (await self.press((await self.ask()).views[0], "accept")).edited
		self.assertIn("Transcripts are on for new tickets", answer["content"])
		self.assertIn("1 year", answer["content"])
		self.assertIsNone(answer["view"])
		self.assertTrue(TranscriptSettings.is_on(GUILD))

	async def test_who_cant(self) :
		click = await self.ask(HELPER)
		self.assertIn("need Manage Server", click.answer)
		self.assertEqual(click.views, [None])

	async def test_rights_lost_in_between(self) :
		view, = (await self.ask()).views
		self.assertIn("need Manage Server", (await self.press(view, "accept", HELPER)).edited["content"])
		self.assertFalse(TranscriptSettings.switched_on(GUILD))

	async def test_the_text_changed_in_between(self) :
		view, = (await self.ask()).views
		with patch.object(TranscriptTerms, "VERSION", 2) :
			self.assertIn("Read them again", (await self.press(view, "accept")).edited["content"])
		self.assertIsNone(TranscriptTransactions().server(GUILD))

	async def test_a_new_version(self) :
		"""No new transcripts until it's accepted, and the server hears that once."""
		self.on()
		save(GUILD, 9)
		ticket, thread = await self.open()
		with patch.object(TranscriptTerms, "VERSION", 2) :
			for _ in range(3) :
				await TranscriptRetention.apply_periods(self.bot)
				await self.drain()
			(user, message), = self.dms
			self.assertEqual(user, OWNER)
			self.assertIn("The terms for storing ticket transcripts changed", message["content"])
			self.assertIn("The terms for storing ticket transcripts changed", self.logged())
			self.assertIn("none are made", TranscriptSettings.show(self.guild))
			check = {check.title : check for check in ModuleChecks.tickets(self.guild)}["Storing ticket transcripts"]
			self.assertIn("accept them", check.text)
			await Tickets.close(ticket, thread, self.by(HELPER), None)
			await self.finish()
			self.assertEqual([row.ticket_number for row in self.stored()], [9])
			self.on(version=2)
			self.assertTrue(TranscriptSettings.is_on(GUILD))
		with TranscriptTransactions().createsession() as session :
			self.assertEqual(len(list(session.scalars(select(TranscriptServers)))), 1)


class TestNotice(FreshCase) :

	async def test_everything_a_member_has_to_know(self) :
		self.on()
		for contact in (False, True) :
			text = TranscriptSettings.what_is_kept(TranscriptSettings.promised(GUILD), contact)
			for part in ("I store a copy", "images included", "for at most 2 years", "show what was agreed", "disputes and safety",
			             "after 5 years only Manage Server", "for up to 10 years, if they write down why",
			             "leave out sensitive details that aren't needed", "/gdpr removal") :
				self.assertIn(part, text)
			self.assertLess(len(text), 1000, "the server's own text has to fit too")

	async def test_what_is_told_is_what_is_saved(self) :
		self.on(period=90)
		ticket, _ = await self.open()
		self.assertIn("for at most 90 days", self.sent[0][1]["content"])
		terms = TranscriptTransactions().terms(ticket.id)
		self.assertEqual((terms.days, terms.dm_copy), (90, True))

	async def test_a_promise_that_couldnt_be_saved(self) :
		self.on()
		with patch.object(TranscriptTransactions, "agree") :
			await self.open()
		self.assertIn("I don't store what is written here", self.sent[0][1]["content"], "and then nothing is stored")


class TestAroundIt(FreshCase) :

	def test_setup_and_help(self) :
		text = steps.of("TICKETS").after(self.guild)
		self.assertIn("/ticket type add", text)
		self.assertIn("/ticket transcripts on", text)
		self.on()
		self.assertNotIn("/ticket transcripts on", steps.of("TICKETS").after(self.guild))
		self.assertLess(len(HelpLayout.HelpLayout.content) + len(HelpLayout.TRANSCRIPTS), 3900)

	async def test_suggestions(self) :
		from modules.Tickets import _marked, _stored
		save(GUILD, 12)
		save(GUILD, 3)
		save(GUILD, 1)
		self.assertEqual([choice.value for choice in await _stored(Click(self.guild, self.by(OWNER)), "1")], [12, 1])
		self.assertEqual([choice.value for choice in await _stored(Click(self.guild, self.by(OWNER)), "")], [12, 3, 1])
		self.assertEqual(await _marked(Click(self.guild, self.by(OWNER)), ""), [])
		self.assertEqual(await _stored(Click(self.guild, self.by(MEMBER)), ""), [])


class TestAsItShips(LifecycleCase) :
	"""Nothing here is patched: this is how the bot runs until the feature is approved."""

	async def test_no_command_does_anything(self) :
		for name, options in (("on", {"stored" : 730}), ("off", {}), ("delete", {"ticket" : 1, "reason" : "x"}),
		                      ("mark", {"keep" : 3650, "reason" : "x", "ticket" : 1}), ("unmark", {"ticket" : 1})) :
			click = await self.command(TicketCommands, f"transcripts_{name}")(**options)
			self.assertEqual(click.answer, TranscriptSettings.NOT_YET, name)
			self.assertEqual(click.views, [None])
		self.assertNotIn(ConfigMapping.TRANSCRIPTS_ENABLED, ConfigData().get_guild(GUILD))

	async def test_nobody_hears_about_it(self) :
		self.assertNotIn("transcripts", steps.of("TICKETS").after(self.guild))
		self.assertNotIn("transcripts", HelpLayout.HelpLayout.content)
		self.assertEqual([check for check in ModuleChecks.tickets(self.guild) if "ranscript" in check.title], [])

	async def test_not_even_when_everything_is_set(self) :
		ConfigData().data[str(GUILD)] |= {ConfigMapping.TRANSCRIPTS_ENABLED : "ENABLED", ConfigMapping.TRANSCRIPT_DAYS : "730"}
		TranscriptTransactions().accept(GUILD, TranscriptTerms.VERSION, OWNER)
		with patch.dict("os.environ", {"TRANSCRIPT_KEY" : "ab" * 32}) :
			self.assertFalse(TranscriptSettings.is_on(GUILD))
			await self.open()
		self.assertIn("I don't store what is written here", self.sent[0][1]["content"])


if __name__ == "__main__" :
	unittest.main()
