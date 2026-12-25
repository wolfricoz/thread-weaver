"""Tests for how long ticket transcripts are stored and who may read them (classes/tickets/TranscriptRetention.py and
api/transcripts.py, overhaul item 07-6)."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import discord
from sqlalchemy import update

from classes.gdpr import Pending
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.permissions import ModuleChecks
from classes.support import RetentionPolicy
from classes.tickets import Tickets, TranscriptCrypto, TranscriptMarks, TranscriptRetention, TranscriptSettings, TranscriptTerms, Transcripts
from database.database import Servers, TicketTypes
from database.transactions.CaseTransactions import CaseTransactions
from database.transactions.TicketTransactions import TicketTransactions
from database.transactions.TranscriptTransactions import TranscriptTransactions
from modules.Tickets import TicketCommands
from resources.configs.ConfigMapping import ConfigMapping
from tasks.TranscriptTask import TranscriptTask
from tests.test_modules.api_helpers import (GUILD as API_GUILD, MEMBER as API_MEMBER, OTHER, ROLE, STAFF, STAFF_ROLE, SetupApiTestCase,
                                            SetupApiTests, TEXT)
from tests.test_modules.test_ticket_panels import GUILD, HELPER, LOBBY, MEMBER, MEMBER_2, OWNER, STAFF_ROOM
from tests.test_modules.test_transcripts import KEY, TranscriptCase

YEAR = 365
# In quotes, so that the helper that reads answers as JSON can read this one too.
HTML = b'"<p>hi</p>"'


def now() -> datetime :
	return datetime.now(timezone.utc)


def save(server_id, number, opener=MEMBER, days=730, age=0, left=None, type_id=None, source=Tickets.PANEL, html=HTML) -> None :
	"""A transcript that was made `age` days ago and goes in `left` days."""
	made, sealed = now() - timedelta(days=age), TranscriptCrypto.pack(html, server_id, number)
	TranscriptTransactions().save(
		server_id, number, source=source, type_name="Help", type_id=type_id, opener_id=opener, html=sealed, size=len(sealed),
		key_id=TranscriptCrypto.key_id_of(sealed), created_at=made, days=days, expires_at=made + timedelta(days=days) if left is None else now() + timedelta(days=left))


class RetentionCase(TranscriptCase) :

	def setUp(self) :
		super().setUp()
		self.approve()
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None, guilds=[self.guild])

	def left(self) -> dict[int, int] :
		"""How many days each transcript still has."""
		return {row.ticket_number : round((row.expires_at - now()) / timedelta(days=1)) for row in self.stored()}

	def purge(self) -> int :
		purge = next(purge for purge in RetentionPolicy.registered() if purge.name == "ticket transcripts")
		return purge.run(purge.days)


class TestPeriods(RetentionCase) :

	def test_expired_transcripts_are_purged(self) :
		save(GUILD, 1, left=-1)
		save(GUILD, 2, left=1)
		save(GUILD, 3, days=9999, age=3651)
		self.assertEqual(self.purge(), 2)
		self.assertEqual(list(self.left()), [2])

	def test_an_expired_one_cant_be_read_before_the_purge(self) :
		save(GUILD, 1, left=-1)
		self.assertIsNone(TranscriptTransactions().get(GUILD, 1))
		self.assertEqual(TranscriptRetention.readable_by(self.by(), 0, 50), ([], 0))

	def test_they_go_with_the_server(self) :
		save(GUILD, 1)
		with TranscriptTransactions().createsession() as session :
			session.execute(update(Servers).where(Servers.id == GUILD).values(active=False, deleted_at=now() - timedelta(days=31)))
			session.commit()
		RetentionPolicy.purge_servers(30)
		self.assertEqual(self.stored(), [])

	def test_a_shorter_period_leaves_30_days(self) :
		save(GUILD, 1, age=650)
		save(GUILD, 2, age=100)
		save(GUILD, 3, age=715)
		warning = self.set(period=90)
		self.assertEqual(self.left(), {1 : 30, 2 : 30, 3 : 15}, "one that would go sooner anyway does")
		self.assertIn("2 transcripts that you already have go sooner", warning)
		self.assertIn("2 transcripts", self.logged())
		self.assertEqual(self.purge(), 0)

	def test_the_30_days_dont_start_again(self) :
		save(GUILD, 1, age=650)
		self.set(period=90)
		before = self.stored()[0].expires_at
		later = now() + timedelta(days=5)
		self.assertEqual(TranscriptTransactions().settle(GUILD, 90, later + timedelta(days=30), marks=False), [])
		self.assertEqual(self.stored()[0].expires_at, before)

	def test_changing_your_mind_loses_nothing(self) :
		save(GUILD, 1, age=650)
		self.set(period=90)
		self.assertEqual(self.set(period=5 * YEAR), "")
		self.assertEqual(self.left(), {1 : 80}, "never longer than the 730 days that the member was told")
		save(GUILD, 2, age=100)
		self.set(period=90)
		self.set(period=2 * YEAR)
		self.assertEqual(self.left()[2], 630)

	async def test_premium_that_ends(self) :
		"""Marks fall back to the server's period, with 30 days' notice."""
		save(GUILD, 1, age=6 * YEAR, left=9)
		save(GUILD, 2, age=YEAR)
		save(GUILD, 3, age=YEAR)
		with patch.object(AccessControl(), "premium", [GUILD]) :
			for number in (1, 2) :
				TranscriptMarks.mark(self.by(OWNER), 10 * YEAR, "A dispute", number=number)
			await TranscriptRetention.apply_periods(self.bot)
			self.assertEqual(self.left(), {1 : 4 * YEAR, 2 : 9 * YEAR, 3 : YEAR})
			self.assertEqual(self.dms, [])
		await TranscriptRetention.apply_periods(self.bot)
		await self.drain()
		self.assertEqual(self.left(), {1 : 30, 2 : YEAR, 3 : YEAR})
		(user, message), = self.dms
		self.assertEqual(user, OWNER)
		self.assertIn("only count with premium, so 2 transcripts that you already have go sooner", message["content"])
		self.assertIn("get premium back before that day", message["content"])
		self.assertIn("only count with premium", self.logged())
		await TranscriptRetention.apply_periods(self.bot)
		await self.drain()
		self.assertEqual(len(self.dms), 1, "warned once")
		with patch.object(AccessControl(), "premium", [GUILD]) :
			await TranscriptRetention.apply_periods(self.bot)
		self.assertEqual(self.left(), {1 : 4 * YEAR, 2 : 9 * YEAR, 3 : YEAR}, "premium is back")

	async def test_the_hourly_task(self) :
		task = TranscriptTask.__new__(TranscriptTask)
		task.bot = self.bot
		with patch.object(Transcripts, "catch_up", side_effect=RuntimeError), \
				patch.object(TranscriptRetention, "apply_periods") as periods, self.assertLogs(level="ERROR") :
			await TranscriptTask.hourly.coro(task)
		periods.assert_awaited_once_with(self.bot)

	async def test_nothing_happens_before_the_approval(self) :
		with patch.object(Pending, "is_pending", return_value=True), \
				patch.object(TranscriptTransactions, "servers") as servers :
			await TranscriptRetention.apply_periods(self.bot)
			self.assertNotIn("Ticket transcripts", self.checks())
		servers.assert_not_called()

	def checks(self) -> dict :
		return {check.title : check for check in ModuleChecks.tickets(self.guild)}

	def test_the_permission_check_knows_the_channel(self) :
		self.assertNotIn("Ticket transcripts", self.checks())
		self.set(channel=self.channel(STAFF_ROOM))
		self.assertFalse(self.checks()["Ticket transcripts"].is_issue)
		ConfigData().add_key(GUILD, ConfigMapping.TRANSCRIPT_CHANNEL, str(LOBBY), overwrite=True)
		self.assertIn("Everyone on the server", self.checks()["Ticket transcripts"].text)

	async def test_the_command_warns(self) :
		save(GUILD, 1, age=650)
		answer = (await self.command(TicketCommands, "transcripts_settings")(stored=90)).answer
		self.assertIn("**Stored for:** 90 days", answer)
		self.assertIn("1 transcript that you already have goes sooner", answer)


class TestReading(RetentionCase) :

	def test_who_may_read(self) :
		kind, other = self.type(), self.type(name="Reports")
		with TranscriptTransactions().createsession() as session :
			session.execute(update(TicketTypes).where(TicketTypes.id == other.id).values(staff_role_id=1))
			session.commit()
		save(GUILD, 1, type_id=kind.id)
		save(GUILD, 2, type_id=other.id)
		save(GUILD, 3)  # its type was removed
		save(GUILD, 4, opener=HELPER, type_id=kind.id, source=Tickets.MODMAIL)
		rows = {number : TranscriptTransactions().get(GUILD, number) for number in (1, 2, 3, 4)}
		for user, readable in ((OWNER, [4, 3, 2, 1]), (HELPER, [1]), (MEMBER_2, []), (MEMBER, [])) :
			member = self.by(user)
			with self.subTest(user=user) :
				self.assertEqual([row.ticket_number for row in TranscriptRetention.readable_by(member, 0, 50)[0]], readable)
				self.assertEqual([n for n in (4, 3, 2, 1) if TranscriptRetention.may_read(member, rows[n])], readable)
				self.assertEqual(TranscriptRetention.may_read_some(member), bool(readable))

	def test_the_owner_reads_their_own_modmail(self) :
		save(GUILD, 1, opener=OWNER, source=Tickets.MODMAIL)
		self.assertTrue(TranscriptRetention.may_read(self.by(OWNER), TranscriptTransactions().get(GUILD, 1)))

	def test_a_case_that_names_a_ticket(self) :
		for number, evidence in enumerate(("See ticket #12", "Ticket 3 and ticket-4.html, ticket number 5", "tickets are 6", "7", None,
		                                   "ticket #99999999999999999999", "Ticket #12a")) :
			CaseTransactions().add(GUILD, type="warn", source="staff", member_id=MEMBER, reason="x", evidence=evidence)
		self.assertEqual(CaseTransactions().tickets_named(GUILD), {12, 3, 4, 5})


BASE = f"/transcripts/{API_GUILD}"


class TestRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("transcripts_router",)
	CALLS = [("GET", BASE, None), ("GET", f"{BASE}/settings", None), ("PUT", f"{BASE}/settings", {"dm" : False}),
	         ("GET", f"{BASE}/1", None), ("GET", f"{BASE}/switch", None),
	         ("PUT", f"{BASE}/switch", {"on" : True, "days" : 730, "accept_terms" : TranscriptTerms.VERSION}),
	         ("GET", f"{BASE}/deleted", None), ("PUT", f"{BASE}/1/mark", {"days" : 3650, "reason" : "A dispute"}),
	         ("DELETE", f"{BASE}/1/mark", None), ("PUT", f"{BASE}/members/77/mark", {"days" : 3650, "reason" : "A dispute"}),
	         ("DELETE", f"{BASE}/members/77/mark", None), ("POST", f"{BASE}/1/delete", {"reason" : "By mistake"})]
	FOREIGN = [("GET", f"{BASE}/2", None), ("PUT", f"{BASE}/2/mark", {"days" : 3650, "reason" : "x"}), ("DELETE", f"{BASE}/2/mark", None),
	           ("POST", f"{BASE}/2/delete", {"reason" : "x"}), ("PUT", f"{BASE}/settings", {"channel_id" : 1201})]

	def setUp(self) :
		super().setUp()
		pending = patch.object(Pending, "is_pending", return_value=False)
		pending.start()
		self.addCleanup(pending.stop)
		keys = patch.dict("os.environ", {TranscriptCrypto.KEY : KEY, TranscriptCrypto.OLD_KEYS : ""})
		keys.start()
		self.addCleanup(keys.stop)
		for guild in (self.guild, self.other) :
			for channel in guild.channels :
				channel.permissions_for = lambda who : discord.Permissions.none() if isinstance(who, discord.Role) \
					else discord.Permissions.all()
		with TranscriptTransactions().createsession() as session :
			for role in (STAFF_ROLE, ROLE) :
				session.add(TicketTypes(server_id=API_GUILD, name=f"Kind {role}", staff_role_id=role, mode="thread", parent_id=TEXT))
			session.commit()
		self.kinds = TicketTransactions().types(API_GUILD)
		save(API_GUILD, 1, opener=77, type_id=self.kinds[0].id)

	def make_foreign(self) :
		save(OTHER, 2)

	def test_every_route(self) :
		"""MEMBER has the role of the second type here, so for the general checks it goes."""
		with TranscriptTransactions().createsession() as session :
			session.delete(session.get(TicketTypes, self.kinds[1].id))
			session.commit()
		self.check_all_routes()

	def test_the_list(self) :
		save(API_GUILD, 3, type_id=self.kinds[1].id)
		answer = self.ok("GET", BASE)
		self.assertEqual(([row["number"] for row in answer["transcripts"]], answer["total"]), ([3, 1], 2))
		self.assertEqual(answer["transcripts"][1]["opener_id"], "77")
		self.assertNotIn("html", answer["transcripts"][0])
		mine = self.ok("GET", BASE, user=API_MEMBER)
		self.assertEqual(([row["number"] for row in mine["transcripts"]], mine["total"]), ([3], 1), "only their own type")

	def test_what_someone_may_not_read_doesnt_exist(self) :
		missing = self.refused("GET", f"{BASE}/9", user=API_MEMBER, status=404)
		self.assertEqual(self.refused("GET", f"{BASE}/1", user=API_MEMBER, status=404), missing)

	def test_one_transcript_cant_run_in_the_dashboard(self) :
		app, sent = self.app, []

		async def listening(scope, receive, send) :
			async def both(message) :
				sent.append(message)
				await send(message)

			await app(scope, receive, both)

		with patch.object(self, "app", listening) :
			self.ok("GET", f"{BASE}/1", user=STAFF)
		self.assertEqual(b"".join(message.get("body", b"") for message in sent), HTML)
		headers = {name.decode() : value.decode() for name, value in sent[0]["headers"]}
		self.assertTrue(headers["content-type"].startswith("text/html"))
		self.assertTrue(headers["content-security-policy"].startswith("sandbox; default-src 'none'"))
		self.assertNotIn("allow-", headers["content-security-policy"])
		self.assertEqual((headers["x-content-type-options"], headers["cache-control"]), ("nosniff", "no-store"))
		self.assertTrue(headers["content-disposition"].startswith("attachment"))

	def test_the_settings(self) :
		with patch.object(AccessControl(), "premium", []) :
			answer = self.ok("PUT", f"{BASE}/settings", {"channel_id" : str(TEXT), "days" : 1825, "dm" : False})
			self.assertEqual((answer["channel_id"], answer["days"], answer["dm"]), (str(TEXT), 1825, False))
			self.assertEqual(answer["limits"], {"least" : 30, "most" : 1825, "marked" : 3650})
			self.refused("PUT", f"{BASE}/settings", {"days" : 1826}, says="5 years at most")
			self.refused("PUT", f"{BASE}/settings", {}, says="Nothing to change")
			self.refused("PUT", f"{BASE}/settings", {"days" : 10 ** 30})
		self.refused("PUT", f"{BASE}/settings", {"days" : 3650}, says="5 years at most")  # with premium, only a mark
		self.assertIsNone(self.ok("PUT", f"{BASE}/settings", {"channel_id" : None})["channel_id"])

	def test_the_switch(self) :
		answer = self.ok("GET", f"{BASE}/switch")
		self.assertEqual((answer["on"], answer["days"], answer["terms"]["accepted"], answer["problem"]), (False, None, None, None))
		self.assertEqual(answer["limits"], {"least" : 30, "most" : 1825, "suggested" : 730})
		self.assertEqual((answer["terms"]["text"], answer["terms"]["version"]), (TranscriptTerms.TEXT, TranscriptTerms.VERSION))
		path, version = f"{BASE}/switch", TranscriptTerms.VERSION
		self.refused("PUT", path, {"on" : True, "days" : 730}, says="accept_terms")
		self.refused("PUT", path, {"on" : True, "accept_terms" : version}, says="days")
		self.refused("PUT", path, {"on" : True, "days" : 730, "accept_terms" : version + 1}, says="Read them again")
		self.refused("PUT", path, {"on" : True, "days" : 3650, "accept_terms" : version}, says="5 years at most")
		self.refused("PUT", path, {"on" : False}, says="off already")
		self.refused("PUT", path, {"on" : True, "days" : 730, "accept_terms" : version}, user=API_MEMBER, status=403)
		answer = self.ok("PUT", path, {"on" : True, "days" : 730, "accept_terms" : version})
		self.assertEqual((answer["on"], answer["days"], answer["terms"]["accepted"]["version"], answer["message"]), (True, 730, version, ""))
		self.assertIsInstance(answer["terms"]["accepted"]["by_id"], str)
		with patch.dict("os.environ", {TranscriptCrypto.KEY : ""}) :
			self.assertIn("no valid key", self.ok("GET", path)["problem"])
		self.assertFalse(self.ok("PUT", path, {"on" : False})["on"])

	def test_marking(self) :
		path, mark = f"{BASE}/1/mark", {"days" : 3650, "reason" : "A dispute"}
		with patch.object(AccessControl(), "premium", []) :
			self.refused("PUT", path, mark, says="needs premium")
		with patch.object(AccessControl(), "premium", [API_GUILD]) :
			answer = self.ok("PUT", path, mark)
			self.assertEqual((answer["mark"]["reason"], answer["mark"]["until"]), ("A dispute", answer["expires_at"]))
			self.refused("PUT", path, mark, user=API_MEMBER, status=404)
			self.assertIsNone(self.ok("DELETE", path)["mark"])
			self.assertIn("#1", self.ok("PUT", f"{BASE}/members/77/mark", mark)["message"])
			self.assertIsNotNone(self.ok("GET", BASE)["transcripts"][0]["mark"])
			self.ok("DELETE", f"{BASE}/members/77/mark")
			self.refused("PUT", f"{BASE}/members/78/mark", mark, says="no stored transcript")

	def test_deleting(self) :
		path = f"{BASE}/1/delete"
		self.refused("POST", path, {"reason" : "x"}, user=API_MEMBER, status=404)
		self.refused("POST", path, {"reason" : " "}, says="Write down why")
		self.refused("POST", path, {"reason" : "x", "images_only" : True}, says="no images")
		self.assertIn("Deleted the transcript of ticket #1", self.ok("POST", path, {"reason" : "By mistake"}, status=200)["message"])
		self.refused("GET", f"{BASE}/1", status=404)
		answer = self.ok("GET", f"{BASE}/deleted")
		self.assertEqual((answer["total"], answer["deleted"][0]["number"], answer["deleted"][0]["reason"]), (1, 1, "By mistake"))
		self.refused("GET", f"{BASE}/deleted", user=API_MEMBER, status=403)

	def test_one_that_cant_be_read(self) :
		with patch.dict("os.environ", {TranscriptCrypto.KEY : "ab" * 32}) :
			self.assertFalse(self.ok("GET", BASE)["transcripts"][0]["readable"])
			self.refused("GET", f"{BASE}/1", says="don't have the key")
			self.ok("POST", f"{BASE}/1/delete", {"reason" : "It can't be read"}, status=200)
		self.assertEqual(self.ok("GET", BASE)["total"], 0)

	def test_waiting_for_approval(self) :
		with patch.object(Pending, "is_pending", return_value=True) :
			for method, path, body in self.CALLS :
				self.refused(method, path, body, status=501, says="aren't available yet")
				self.refused(method, path, body, user=14, status=403)


if __name__ == "__main__" :
	unittest.main()
