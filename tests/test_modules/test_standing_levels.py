"""Tests for the levels of member standing and their settings (classes/standing/Levels.py and Setup.py, /standing,
overhaul items 15-3 and 15-5). The boundaries are checked on made-up signals; the rest runs on the test database.
"""
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import discord

from discord.app_commands import Choice

from classes.automation.common import Refused
from classes.banwatch import BanWatch
from classes.gdpr import Pending
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.standing import Levels, Setup
from classes.standing.Levels import Level, THRESHOLDS
from classes.standing.Signals import CaseFact, Signals
from data.enums.Cases import CaseSource, CaseType
from database.transactions.EscalationTransactions import EscalationTransactions
from modules.Standing import StandingCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.test_standing_signals import GUILD, MEMBER, NOW, OTHER_GUILD, OWNER, StandingCase
from tests.test_modules.test_ticket_panels import Click

DEFAULTS = {name : threshold.default for name, threshold in THRESHOLDS.items()}


def fact(kind=CaseType.WARN, days=0.0, escalated=False) -> CaseFact :
	return CaseFact(kind, escalated, NOW - timedelta(days=days))


def signals(*cases, days_here=200, here=True, points=0, credits=0, **options) -> Signals :
	return Signals(**{"now" : NOW, "account_days" : 1000, "here" : here, "days_here" : days_here, "points" : points,
	                  "first_step" : None, "kick_step" : None, "cases" : cases, "hits" : 0, "credits" : credits, **options})


class TestLevels(unittest.TestCase) :

	def level(self, *cases, limits=None, **options) -> Level :
		return Levels.decide(signals(*cases, **options), DEFAULTS | (limits or {})).level

	def test_the_good_levels_by_days(self) :
		for days, credits, level in ((0, 99, Level.NEUTRAL), (29, 0, Level.NEUTRAL), (30, 0, Level.GOOD), (179, 99, Level.GOOD),
		                             (180, 0, Level.OUTSTANDING), (364, 25, Level.OUTSTANDING), (365, 24, Level.OUTSTANDING),
		                             (365, 25, Level.PILLAR), (4000, 0, Level.OUTSTANDING), (4000, 500, Level.PILLAR)) :
			with self.subTest(days=days, credits=credits) :
				self.assertEqual(self.level(days_here=days, credits=credits), level)

	def test_the_good_levels_by_cases(self) :
		for ago, level in ((364.9, Level.OUTSTANDING), (365, Level.PILLAR), (179.9, Level.GOOD), (180, Level.OUTSTANDING),
		                   (89.9, Level.NEUTRAL), (90, Level.GOOD), (30, Level.NEUTRAL)) :
			with self.subTest(ago=ago) :
				self.assertEqual(self.level(fact(days=ago), days_here=800, credits=30), level)

	def test_watch(self) :
		self.assertEqual(self.level(fact(days=29.9)), Level.WATCH, "a warning that is worth no points still counts")
		self.assertEqual(self.level(fact(days=30)), Level.NEUTRAL)
		self.assertEqual(self.level(points=1), Level.WATCH)
		self.assertEqual(self.level(points=0), Level.OUTSTANDING)

	def test_concern(self) :
		for kind in (CaseType.TIMEOUT, CaseType.KICK) :
			self.assertEqual(self.level(fact(kind, days=89.9)), Level.CONCERN)
			self.assertEqual(self.level(fact(kind, days=90)), Level.GOOD)
		for points, level in ((2, Level.WATCH), (3, Level.CONCERN), (8, Level.CONCERN)) :
			self.assertEqual(self.level(points=points, first_step=3, kick_step=9), level)

	def test_repeat_offender(self) :
		for points, level in ((8, Level.CONCERN), (9, Level.REPEAT), (50, Level.REPEAT)) :
			self.assertEqual(self.level(points=points, first_step=3, kick_step=9), level)
		self.assertEqual(self.level(points=50, first_step=3), Level.CONCERN, "without a kick step")
		steps = [fact(CaseType.TIMEOUT, days, escalated=True) for days in (1, 40, 89.9)]
		self.assertEqual(self.level(*steps), Level.REPEAT)
		self.assertEqual(self.level(*steps[:2]), Level.CONCERN)
		self.assertEqual(self.level(*steps[:2], fact(CaseType.TIMEOUT, 90, escalated=True)), Level.CONCERN)
		self.assertEqual(self.level(*steps[:2], fact(CaseType.TIMEOUT, 50)), Level.CONCERN, "staff made that one")

	def test_the_worst_level_wins(self) :
		everything = [fact(), fact(CaseType.KICK), *(fact(CaseType.TIMEOUT, 5, escalated=True) for _ in range(3))]
		self.assertEqual(self.level(*everything, days_here=900, credits=100, points=4, first_step=3), Level.REPEAT)
		self.assertEqual(self.level(*everything[:2], days_here=900, credits=100, points=4), Level.CONCERN)
		self.assertEqual(self.level(everything[0], days_here=900, credits=100, points=1), Level.WATCH)

	def test_someone_who_left_or_has_no_join_date(self) :
		for here in (False, None, True) :
			self.assertEqual(self.level(days_here=None, here=here, credits=99), Level.NEUTRAL)
			self.assertEqual(self.level(fact(CaseType.KICK), days_here=None, here=here), Level.CONCERN)
		self.assertIn(("Time in this server", "not in this server"),
		              Levels.decide(signals(days_here=None, here=False), DEFAULTS).breakdown())
		self.assertIn(("Time in this server", "unknown"), Levels.decide(signals(days_here=None), DEFAULTS).breakdown())

	def test_tuned_thresholds(self) :
		for limits, options, level in (
				({"good_days" : 7}, {"days_here" : 7}, Level.GOOD), ({"good_days" : 60}, {"days_here" : 59}, Level.NEUTRAL),
				({"pillar_credits" : 0}, {"days_here" : 365}, Level.PILLAR),
				({"watch_points" : 3}, {"points" : 2}, Level.OUTSTANDING), ({"watch_points" : 3}, {"points" : 3}, Level.WATCH),
				# A level never comes before the ones below it.
				({"good_days" : 500}, {"days_here" : 400, "credits" : 99}, Level.NEUTRAL),
				({"outstanding_days" : 900}, {"days_here" : 400, "credits" : 99}, Level.GOOD)) :
			with self.subTest(limits=limits) :
				self.assertEqual(self.level(limits=limits, **options), level)
		self.assertEqual(self.level(fact(days=9), limits={"watch_days" : 9}), Level.NEUTRAL)
		self.assertEqual(self.level(fact(CaseType.KICK, days=99), limits={"concern_days" : 100}), Level.CONCERN)
		steps = [fact(CaseType.TIMEOUT, days, escalated=True) for days in (1, 5)]
		self.assertEqual(self.level(*steps, limits={"repeat_escalations" : 2}), Level.REPEAT)
		self.assertEqual(self.level(*steps, limits={"repeat_escalations" : 2, "repeat_days" : 5}), Level.CONCERN)

	def test_the_breakdown_has_every_signal_and_the_rule(self) :
		found = Levels.decide(signals(fact(), fact(CaseType.TIMEOUT, 3, escalated=True), days_here=12, points=2, credits=7,
		                              hits=4), DEFAULTS)
		self.assertEqual(found.title, "Concern (level 6 of 7)")
		self.assertEqual(found.breakdown(), [
			("Why", "a timeout or kick in the last 90 days"), ("Account age", "1000 days"), ("Time in this server", "12 days"),
			("Infraction points (last 30 days)", "2"), ("Cases (last 90 days)", "2 (warn 1, timeout 1; 1 from escalation)"),
			("Automod hits (last 30 days)", "4"), ("Solved-answer credits", "7")])
		self.assertIn(("Last case", "120 days ago"), Levels.decide(signals(fact(days=120)), DEFAULTS).breakdown())


class TestBansElsewhere(unittest.TestCase) :
	"""How much bans in other servers weigh."""

	def weighed(self, *cases, bans=1, **options) -> Levels.Standing :
		return Levels.weigh(Levels.decide(signals(*cases, **options), DEFAULTS), bans)

	def test_one_step_at_most(self) :
		for bans in (1, 2, 500) :
			self.assertEqual(self.weighed(days_here=100, bans=bans).level, Level.NEUTRAL)
			self.assertEqual(self.weighed(days_here=5, bans=bans).level, Level.WATCH)
			self.assertEqual(self.weighed(days_here=None, here=False, bans=bans).level, Level.WATCH)

	def test_never_to_concern_or_below(self) :
		for options, level in (({"points" : 1}, Level.WATCH), ({"points" : 3, "first_step" : 3}, Level.CONCERN),
		                       ({"points" : 9, "kick_step" : 9}, Level.REPEAT)) :
			found = self.weighed(days_here=5, bans=500, **options)
			self.assertEqual(found.level, level)
			self.assertIn(("Bans known to Banwatch", "500 (this doesn't lower the level further)"), found.breakdown())

	def test_not_at_all_for_someone_who_is_here_long_without_cases(self) :
		self.assertEqual(self.weighed(days_here=179).level, Level.NEUTRAL)
		self.assertEqual(self.weighed(days_here=180).level, Level.OUTSTANDING)
		self.assertEqual(self.weighed(fact(days=90), days_here=180).level, Level.GOOD)
		self.assertEqual(self.weighed(fact(days=89.9), days_here=180).level, Level.WATCH)
		self.assertEqual(self.weighed(days_here=365, credits=25, bans=500).level, Level.PILLAR)

	def test_the_number_is_always_shown_when_it_is_known(self) :
		self.assertIn(("Bans known to Banwatch", "0"), self.weighed(bans=0).breakdown())
		self.assertEqual(self.weighed(bans=0, days_here=100).level, Level.GOOD)
		value = dict(self.weighed(bans=3, days_here=100).breakdown())["Bans known to Banwatch"]
		self.assertEqual(value, "3 (this lowered the level by one step, from Good standing)")
		self.assertIn("180+ days here", dict(self.weighed(bans=3).breakdown())["Bans known to Banwatch"])
		unknown = self.weighed(bans=None, days_here=100)
		self.assertEqual(unknown.level, Level.GOOD)
		self.assertNotIn("Bans known to Banwatch", dict(unknown.breakdown()))


class TestStandingOf(StandingCase) :

	async def test_banwatch_is_only_asked_when_the_server_wants_it(self) :
		self.person(MEMBER, joined=100)
		with patch.object(BanWatch, "fetchBanCount", return_value=4) as ask :
			for stored in (None, "DISABLED", "nonsense", "") :
				self.config[GUILD][ConfigMapping.STANDING_BANWATCH] = stored
				found = await Levels.standing_of(self.guild, MEMBER)
				self.assertEqual((found.level, found.bans), (Level.GOOD, None))
			ask.assert_not_called()
			self.config[GUILD][ConfigMapping.STANDING_BANWATCH] = "ENABLED"
			found = await Levels.standing_of(self.guild, MEMBER)
			self.assertEqual((found.level, found.bans), (Level.NEUTRAL, 4))
			ask.assert_awaited_once_with(MEMBER)
			self.config[GUILD][Modules.get(Modules.MODERATION).key] = "DISABLED"
			self.assertIsNone(await Levels.bans_of(GUILD, MEMBER))
			ask.assert_awaited_once()

	async def test_an_outage_only_leaves_the_number_out(self) :
		self.config[GUILD][ConfigMapping.STANDING_BANWATCH] = "ENABLED"
		with patch.object(BanWatch, "fetchBanCount", return_value=None) :
			found = await Levels.standing_of(self.guild, MEMBER)
		self.assertEqual((found.level, found.bans), (Level.OUTSTANDING, None))


	async def test_from_the_database(self) :
		self.assertEqual((await Levels.standing_of(self.guild, MEMBER)).level, Level.OUTSTANDING)
		self.case(CaseType.WARN)
		self.assertEqual((await Levels.standing_of(self.guild, MEMBER)).level, Level.WATCH)
		EscalationTransactions().set(GUILD, 1, "kick", None)
		self.assertEqual((await Levels.standing_of(self.guild, MEMBER)).level, Level.REPEAT)

	async def test_old_cases_count_as_far_back_as_the_thresholds_look(self) :
		self.person(MEMBER, joined=2000)
		self.credit(25)
		self.case(CaseType.WARN, days=600)
		self.assertEqual((await Levels.standing_of(self.guild, MEMBER)).level, Level.PILLAR)
		self.config[GUILD][ConfigMapping.STANDING_PILLAR_CLEAN_DAYS] = "700"
		self.assertEqual((await Levels.standing_of(self.guild, MEMBER)).level, Level.OUTSTANDING)

	async def test_someone_who_left_and_someone_discord_wont_say_anything_about(self) :
		self.guild.people.clear()
		self.case(CaseType.KICK, source=CaseSource.STAFF)
		found = await Levels.standing_of(self.guild, MEMBER)
		self.assertEqual((found.level, found.signals.here), (Level.CONCERN, False))
		self.guild.fetch_member.side_effect = discord.HTTPException(MagicMock(status=500), "no")
		self.assertIsNone((await Levels.standing_of(self.guild, MEMBER)).signals.here)
		self.guild.fetch_member.side_effect = None
		self.guild.fetch_member.return_value = SimpleNamespace(joined_at=NOW - timedelta(days=5))
		self.assertEqual((await Levels.standing_of(self.guild, MEMBER)).signals.days_here, 5)

	async def test_not_while_the_module_is_off(self) :
		self.config[GUILD].clear()
		with patch.object(Levels, "work_out") as work :
			self.assertIsNone(await Levels.standing_of(self.guild, MEMBER))
		work.assert_not_called()

	def test_stored_thresholds_are_never_trusted(self) :
		key = ConfigMapping.STANDING_GOOD_DAYS
		for stored, expected in (("45", 45), (" 45 ", 45), (45, 45), ("1", 1), ("3650", 3650), ("0", 30), ("3651", 30), ("-5", 30),
		                         ("", 30), ("abc", 30), ("4.5", 30), ("²", 30), ("9" * 5000, 30), (None, 30), (True, 30)) :
			with self.subTest(str(stored)[:20]) :
				self.config[GUILD][key] = stored
				self.assertEqual(Levels.thresholds(GUILD)["good_days"], expected)
		self.config[GUILD][ConfigMapping.STANDING_PILLAR_CREDITS] = "0"
		self.assertEqual(Levels.thresholds(GUILD)["pillar_credits"], 0)
		self.assertEqual(Levels.thresholds(OTHER_GUILD), DEFAULTS)

	def test_every_threshold_has_a_key_a_default_and_an_option(self) :
		options = {p.name for p in StandingCommands.settings.parameters}
		self.assertEqual(options - {"reset"}, set(THRESHOLDS))
		self.assertEqual(len({t.key for t in THRESHOLDS.values()}), len(THRESHOLDS))
		for name, threshold in THRESHOLDS.items() :
			self.assertTrue(threshold.lowest <= threshold.default <= threshold.highest, name)
			option = next(p for p in StandingCommands.settings.parameters if p.name == name)
			self.assertEqual((option.min_value, option.max_value), (threshold.lowest, threshold.highest), name)
			self.assertIn(f"default {threshold.default}", option.description)


class SettingsCase(StandingCase) :

	def setUp(self) :
		super().setUp()
		self.log = patch.object(Setup, "log_changes_by").start()
		self.owner = self.person(OWNER)

	async def run_command(self, command, **options) -> str :
		click = Click(self.guild, self.owner, command=SimpleNamespace(qualified_name="standing"))
		await command.callback(StandingCommands(None), click, **options)
		return click.answer


class TestSettings(SettingsCase) :

	async def test_see_change_and_reset(self) :
		self.assertIn("Good standing: days in the server: **30**", await self.run_command(StandingCommands.settings))
		self.log.assert_not_called()
		answer = await self.run_command(StandingCommands.settings, good_days=45, pillar_credits=0)
		self.assertIn("Good standing: days in the server: **45** (default 30)", answer)
		self.assertEqual(self.log.call_args.args[2],
		                 {ConfigMapping.STANDING_GOOD_DAYS : 45, ConfigMapping.STANDING_PILLAR_CREDITS : 0})
		self.assertEqual(Levels.thresholds(GUILD), DEFAULTS | {"good_days" : 45, "pillar_credits" : 0})
		await self.run_command(StandingCommands.settings, watch_days=10, reset=True)
		ConfigData().load_guild(GUILD)
		self.assertEqual(Levels.thresholds(GUILD), DEFAULTS | {"watch_days" : 10})
		self.assertEqual(set(self.log.call_args.args[2]), {ConfigMapping.STANDING_GOOD_DAYS, ConfigMapping.STANDING_PILLAR_CREDITS,
		                                                   ConfigMapping.STANDING_WATCH_DAYS})

	async def test_the_banwatch_switch(self) :
		on, off = Choice(name="on", value="ENABLED"), Choice(name="off", value="DISABLED")
		self.assertIn("Banwatch: **off**", await self.run_command(StandingCommands.settings))
		with patch.object(BanWatch, "connected", False) :
			self.assertIn("not connected to Banwatch", await self.run_command(StandingCommands.banwatch, switch=on))
		self.assertTrue(Levels.banwatch_on(GUILD))
		self.assertFalse(Levels.banwatch_on(OTHER_GUILD))
		self.assertEqual(self.log.call_args.args[2], {ConfigMapping.STANDING_BANWATCH : "ENABLED"})
		with patch.object(BanWatch, "connected", True) :
			self.assertNotIn("⚠️", await self.run_command(StandingCommands.banwatch, switch=on))
		self.assertIn("no longer", await self.run_command(StandingCommands.banwatch, switch=off))
		self.assertFalse(Levels.banwatch_on(GUILD))

	def test_refusals_change_nothing(self) :
		for changes, says in (({}, "nothing to change"), ({"nope" : 5}, "no such"), ({"good_days" : 0}, "1 to 3650"),
		                      ({"good_days" : 5, "watch_points" : 1001}, "1 to 1000")) :
			with self.assertRaisesRegex(Refused, says) :
				Setup.set_thresholds(self.owner, changes)
		self.assertEqual(Levels.thresholds(GUILD), DEFAULTS)
		self.log.assert_not_called()


class TestPending(SettingsCase) :
	"""What Pending.py does: it can also take the feature back."""
	approved = False

	async def test_nothing_is_worked_out_or_changed(self) :
		self.assertFalse(Levels.available(GUILD))
		with patch.object(Levels, "work_out") as work, patch.object(Levels, "find") as find :
			self.assertIsNone(await Levels.standing_of(self.guild, MEMBER))
		work.assert_not_called()
		find.assert_not_called()
		for options in ({}, {"good_days" : 45}, {"reset" : True}) :
			self.assertEqual(await self.run_command(StandingCommands.settings, **options), f"❌ {Setup.NOT_YET}")
		self.assertEqual(Levels.thresholds(GUILD), DEFAULTS)
		switch = Choice(name="on", value="ENABLED")
		self.assertEqual(await self.run_command(StandingCommands.banwatch, switch=switch), f"❌ {Setup.NOT_YET}")
		self.assertFalse(Levels.banwatch_on(GUILD))

	async def test_banwatch_is_never_asked(self) :
		self.config[GUILD][ConfigMapping.STANDING_BANWATCH] = "ENABLED"
		with patch.object(BanWatch, "fetchBanCount") as ask :
			self.assertIsNone(await Levels.bans_of(GUILD, MEMBER))
			self.assertIsNone(await Levels.standing_of(self.guild, MEMBER))
		ask.assert_not_called()

	def test_no_setting_switches_it_on(self) :
		self.config[GUILD] |= {"STANDING" : "ENABLED", "PENDING" : "", Modules.KEY_PREFIX + "STANDING" : "ENABLED"}
		with patch.dict("os.environ", {"STANDING" : "TRUE", "PENDING" : ""}) :
			self.assertFalse(Levels.available(GUILD))


class TestBanwatchPending(SettingsCase) :
	"""As it ships: standing works, and Banwatch waits."""

	def setUp(self) :
		super().setUp()
		patch("classes.gdpr.Pending.is_pending", side_effect=lambda name : name == Levels.BANWATCH).start()

	async def test_never_asked_whatever_is_stored(self) :
		self.config[GUILD][ConfigMapping.STANDING_BANWATCH] = "ENABLED"
		with patch.object(BanWatch, "fetchBanCount") as ask :
			self.assertIsNone(await Levels.bans_of(GUILD, MEMBER))
			self.assertIsNotNone(await Levels.standing_of(self.guild, MEMBER))
		ask.assert_not_called()

	async def test_can_only_be_switched_off(self) :
		answer = await self.run_command(StandingCommands.banwatch, switch=Choice(name="on", value="ENABLED"))
		self.assertEqual(answer, f"❌ {Setup.BANWATCH_NOT_YET}")
		self.log.assert_not_called()
		self.assertFalse(Levels.banwatch_on(GUILD))
		self.config[GUILD][ConfigMapping.STANDING_BANWATCH] = "ENABLED"
		await self.run_command(StandingCommands.banwatch, switch=Choice(name="off", value="DISABLED"))
		self.assertFalse(Levels.banwatch_on(GUILD))

	def test_this_is_what_ships(self) :
		patch.stopall()
		self.assertEqual((Pending.is_pending(Levels.FEATURE), Pending.is_pending(Levels.BANWATCH)), (False, True))



if __name__ == "__main__" :
	unittest.main()
