"""Tests for the signals of member standing (classes/standing/Signals.py, overhaul item 15-2), on the test database.

StandingCase is shared with test_standing_levels.py and test_standing_display.py.
"""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import event

from classes.kernel import Modules, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.standing import Signals
from data.enums.Cases import CaseSource, CaseType
from database.database import AutomodInfractions, ForumSolveCredits, ModCases, create_bot_database, drop_bot_database, engine
from database.transactions.DatabaseTransactions import DatabaseTransactions
from database.transactions.EscalationTransactions import EscalationTransactions
from database.transactions.ServerTransactions import ServerTransactions

GUILD, OTHER_GUILD = 1901, 1902
NOW = datetime.now(timezone.utc)
# Accounts made 1000 days ago; an ID holds the moment it was made.
MEMBER = discord.utils.time_snowflake(NOW - timedelta(days=1000, hours=1))
SOMEONE, OWNER, MOD, PLAIN = MEMBER + 1, 21, 22, 23
CHANNEL = 501


class StandingCase(unittest.IsolatedAsyncioTestCase) :
	"""Two servers with the Moderation module on, and the review of standing approved."""
	approved = True

	def setUp(self) :
		create_bot_database()
		self.addCleanup(drop_bot_database)
		self.addCleanup(patch.stopall)
		StaffScopes.clear_cache()
		self.addCleanup(StaffScopes.clear_cache)
		self.config = {}
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", f"Server {guild_id}", 5, "")
			self.config[guild_id] = {Modules.get(Modules.MODERATION).key : "ENABLED"}
		patch.dict(ConfigData().data, {str(guild_id) : config for guild_id, config in self.config.items()}).start()
		if self.approved :
			patch("classes.gdpr.Pending.is_pending", return_value=False).start()
		# Even a test that switches Banwatch on never reaches it.
		patch.dict("os.environ", {"BANWATCH_URL" : "", "BANWATCH_TOKEN" : ""}).start()
		self.guild = self.make_guild(GUILD)
		self.member = self.person(MEMBER, joined=200)

	def make_guild(self, guild_id) :
		people = {}
		guild = SimpleNamespace(id=guild_id, name=f"Server {guild_id}", owner_id=OWNER, people=people,
		                        get_member=people.get, fetch_member=AsyncMock(
				side_effect=discord.NotFound(MagicMock(status=404), "Unknown Member")))
		return guild

	def person(self, user_id, joined=200, guild=None, **permissions) :
		"""A member who joined this many days ago; None: Discord gives no date."""
		guild = guild or self.guild
		person = MagicMock(spec=discord.Member, id=user_id, guild=guild, bot=False, roles=[], mention=f"<@{user_id}>",
		                   joined_at=None if joined is None else datetime.now(timezone.utc) - timedelta(days=joined, minutes=1),
		                   guild_permissions=discord.Permissions(**permissions))
		person.name = person.display_name = f"user{user_id}"
		guild.people[user_id] = person
		return person

	@staticmethod
	def add(*rows) :
		with DatabaseTransactions().createsession() as session :
			session.add_all(rows)
			session.commit()

	def case(self, kind=CaseType.WARN, days=0.0, source=CaseSource.STAFF, member_id=MEMBER, guild_id=GUILD) :
		self.number = getattr(self, "number", 0) + 1
		self.add(ModCases(server_id=guild_id, number=self.number, type=kind, source=source, member_id=member_id,
		                  moderator_id=MOD, reason="a secret reason",
		                  created_at=datetime.now(timezone.utc) - timedelta(days=days)))

	def hit(self, days=0.0, member_id=MEMBER, guild_id=GUILD) :
		self.add(AutomodInfractions(server_id=guild_id, member_id=member_id, rule_type="words", action="log", channel_id=CHANNEL,
		                            created_at=datetime.now(timezone.utc) - timedelta(days=days)))

	def credit(self, times=1, member_id=MEMBER, guild_id=GUILD) :
		self.add(*(ForumSolveCredits(server_id=guild_id, thread_id=100 + n, helper_id=member_id, credited_by=SOMEONE)
		           for n in range(times)))


class TestSignals(StandingCase) :

	def collect(self, member="member", days=365) :
		member = self.member if member == "member" else member
		return Signals.collect(GUILD, MEMBER, member, member is not None, days)

	def test_someone_without_any_history(self) :
		signals = self.collect()
		self.assertEqual((signals.account_days, signals.days_here, signals.points, signals.cases, signals.hits, signals.credits),
		                 (1000, 200, 0, (), 0, 0))
		self.assertEqual((signals.first_step, signals.kick_step), (None, None))

	def test_dates(self) :
		self.assertEqual(Signals.account_age(MEMBER, NOW), 1000)
		self.assertEqual(Signals.account_age(discord.utils.time_snowflake(NOW + timedelta(days=2)), NOW), 0)
		member = SimpleNamespace(joined_at=NOW - timedelta(days=30))
		self.assertEqual(Signals.time_here(member, NOW), 30)
		self.assertEqual(Signals.time_here(member, NOW - timedelta(seconds=1)), 29)
		self.assertIsNone(Signals.time_here(None, NOW), "they left")
		self.assertIsNone(Signals.time_here(SimpleNamespace(joined_at=None), NOW), "no join date")

	def test_cases_and_points(self) :
		self.case(CaseType.KICK, days=100)
		self.case(CaseType.TIMEOUT, days=40, source=CaseSource.ESCALATION)
		self.case(CaseType.WARN, days=29.9)
		self.case(CaseType.TIMEOUT, days=1)
		self.case(CaseType.NOTE)
		signals = self.collect(days=90)
		self.assertEqual([(case.kind, case.escalated) for case in signals.cases],
		                 [("timeout", False), ("warn", False), ("timeout", True)])
		self.assertEqual([len(signals.cases_in(days)) for days in (1, 2, 30, 41)], [0, 1, 2, 3])
		self.assertEqual(signals.points, 3)
		self.assertNotIn("secret", repr(signals))

	def test_a_case_counts_until_exactly_so_many_days(self) :
		case = Signals.CaseFact("warn", False, NOW - timedelta(days=30))
		signals = Signals.collect(GUILD, MEMBER, None, False, 90, NOW)
		for moment, counted in ((NOW - timedelta(seconds=1), 1), (NOW, 0)) :
			self.assertEqual(len(Signals.Signals(**{**vars(signals), "now" : moment, "cases" : (case,)}).cases_in(30)), counted)

	def test_escalation_steps(self) :
		for points, action in ((9, "kick"), (3, "timeout"), (6, "timeout"), (12, "kick")) :
			EscalationTransactions().set(GUILD, points, action, None)
		self.assertEqual(Signals.steps(GUILD), (3, 9))
		self.assertEqual(Signals.steps(OTHER_GUILD), (None, None))

	def test_automod_hits_of_the_last_30_days(self) :
		for days in (0, 29.9, 30.1, 200) :
			self.hit(days)
		self.assertEqual(self.collect().hits, 2)

	def test_credits(self) :
		self.credit(3)
		self.assertEqual(self.collect().credits, 3)

	def test_nothing_of_another_member_or_server(self) :
		for options in ({"member_id" : SOMEONE}, {"guild_id" : OTHER_GUILD}) :
			self.case(**options)
			self.hit(**options)
			self.credit(**options)
		signals = self.collect()
		self.assertEqual((signals.points, signals.cases, signals.hits, signals.credits), (0, (), 0, 0))
		self.assertEqual(Signals.servers(MEMBER), {OTHER_GUILD})
		self.assertEqual(Signals.servers(SOMEONE), {GUILD})
		self.assertEqual(Signals.servers(5), set())

	def test_nothing_is_written(self) :
		self.case()
		statements = []

		def remember(_, __, statement, *___) :
			statements.append(statement.split()[0].upper())

		event.listen(engine, "before_cursor_execute", remember)
		self.addCleanup(event.remove, engine, "before_cursor_execute", remember)
		self.collect()
		self.assertEqual(set(statements), {"SELECT"})


if __name__ == "__main__" :
	unittest.main()
