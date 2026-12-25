"""Tests for api/standing.py: the settings of member standing from the dashboard (overhaul items
15-3 and 15-5)."""
import unittest
from unittest.mock import patch

from classes.standing import Levels, Setup
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.api_helpers import GUILD, OTHER, SetupApiTestCase, SetupApiTests, STAFF

PATH = f"/standing/{GUILD}"


class TestStandingRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("standing_router",)
	CALLS = [("GET", PATH, None), ("PUT", PATH, {"thresholds" : {"good_days" : 45}})]

	def setUp(self) :
		super().setUp()
		pending = patch("classes.gdpr.Pending.is_pending", return_value=False)
		self.pending = pending.start()
		self.addCleanup(pending.stop)
		log = patch.object(Setup, "log_changes_by")
		self.log = log.start()
		self.addCleanup(log.stop)

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_thresholds(self) :
		self.assertEqual(self.ok("GET", PATH)["thresholds"]["good_days"],
		                 {"value" : 30, "default" : 30, "lowest" : 1, "highest" : 3650, "about" : "Good standing: days in the server"})
		changed = self.ok("PUT", PATH, {"thresholds" : {"good_days" : 45, "pillar_credits" : 0}}, user=STAFF)
		self.assertEqual((changed["thresholds"]["good_days"]["value"], changed["thresholds"]["pillar_credits"]["value"]), (45, 0))
		self.assertEqual(self.log.call_args.args[2],
		                 {ConfigMapping.STANDING_GOOD_DAYS : 45, ConfigMapping.STANDING_PILLAR_CREDITS : 0})
		self.assertEqual(self.ok("PUT", PATH, {"thresholds" : {"good_days" : None}})["thresholds"]["good_days"]["value"], 30)
		self.assertEqual(Levels.thresholds(OTHER)["good_days"], 30)

	def test_the_banwatch_switch(self) :
		self.assertFalse(self.ok("GET", PATH)["banwatch"])
		self.assertTrue(self.ok("PUT", PATH, {"banwatch" : True})["banwatch"])
		self.assertEqual(self.log.call_args.args[2], {ConfigMapping.STANDING_BANWATCH : "ENABLED"})
		self.assertFalse(Levels.banwatch_on(OTHER))
		self.assertTrue(self.ok("PUT", PATH, {"thresholds" : {}})["banwatch"], "what isn't sent stays")
		self.assertFalse(self.ok("PUT", PATH, {"banwatch" : False})["banwatch"])

	def test_refusals(self) :
		for body, says in (({"thresholds" : {"good_days" : 0}}, "1 to 3650"), ({"thresholds" : {"nope" : 5}}, "no such"),
		                   ({"thresholds" : {"good_days" : "45"}}, ""), ({"thresholds" : {"good_days" : True}}, ""), ({"nope" : 1}, ""), ({"banwatch" : "on"}, "")) :
			with self.subTest(str(body)) :
				self.refused("PUT", PATH, body, says=says)
		self.assertEqual(self.ok("GET", PATH)["thresholds"]["good_days"]["value"], 30)

	def test_banwatch_waits_and_then_nothing_is_saved(self) :
		self.pending.side_effect = lambda name : name == Levels.BANWATCH
		self.refused("PUT", PATH, {"banwatch" : True, "thresholds" : {"good_days" : 45}}, says="isn't available yet")
		self.assertEqual(self.ok("GET", PATH)["thresholds"]["good_days"]["value"], 30)
		self.ok("PUT", PATH, {"banwatch" : False, "thresholds" : {"good_days" : 45}})
		self.assertEqual(self.ok("GET", PATH)["thresholds"]["good_days"]["value"], 45)

	def test_not_available_before_the_review_is_approved(self) :
		self.pending.return_value = True
		for method, path, body in self.CALLS :
			self.refused(method, path, body, says="isn't available yet")
		self.log.assert_not_called()


if __name__ == "__main__" :
	unittest.main()
