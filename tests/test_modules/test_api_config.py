"""Tests for the dashboard API (api/config.py, api/status.py, api/modules.py, overhaul item 11-1).

Requests go through the real routers as ASGI calls (Starlette's TestClient needs httpx, which the bot doesn't
use), with the test database behind them and Discord stubbed. Every route must refuse a missing or wrong token
before it does anything.
"""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI

import api
from api.auth.auth import Auth
from classes import configsetup
from classes.kernel import Modules
from classes.kernel.config.utils import ConfigUtils
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.support.PermissionNotice import CORE_GUILD_PERMISSIONS
from database.database import create_bot_database, drop_bot_database
from database.transactions.ConfigTransactions import ConfigTransactions
from database.transactions.DatabaseTransactions import DatabaseTransactions
from database.transactions.ServerTransactions import ServerTransactions
from resources.configs.ConfigMapping import ConfigMapping

GUILD, ELSEWHERE = 1101, 1102
TOKEN = "test-token"
FORUMS_KEY = Modules.get(Modules.FORUMS).key

# Every route item 11-1 adds, with a body the route accepts.
NEW_ROUTES = [
	("POST", f"/config/refresh/{GUILD}", None),
	("POST", f"/config/{GUILD}/autosetup", None),
	("POST", f"/config/{GUILD}/permissioncheck", None),
	("GET", f"/config/{GUILD}/permissions", None),
	("POST", f"/config/{GUILD}/changes/log", {"AUTOMOD_LOG" : "5"}),
	("POST", "/ping", None),
	("GET", f"/modules/{GUILD}", None),
	("PUT", f"/modules/{GUILD}", {"FORUMS" : True}),
]


class ApiTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(GUILD, "Owner", "Test server", 10, "")
		self.permissions = SimpleNamespace(**{perm : True for perm in CORE_GUILD_PERMISSIONS})
		self.permissions.manage_roles = True
		self.guild = SimpleNamespace(id=GUILD, name="Test server", unavailable=False, roles=[], owner=None, self_role=None,
		                             me=SimpleNamespace(guild_permissions=self.permissions,
		                                                top_role=SimpleNamespace(id=9, name="Bot")))
		self.app = FastAPI()
		for name in api.__all__ :
			self.app.include_router(getattr(api, name))
		self.app.state.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == GUILD else None)
		for p in (patch.object(Auth, "_TOKEN", TOKEN), patch("api.auth.auth.API_IP_WHITELIST", ["127.0.0.1"]),
		          patch.dict(ConfigData().data, clear=True)) :
			p.start()
			self.addCleanup(p.stop)
		self.clear_queue()

	def tearDown(self) :
		self.clear_queue()
		drop_bot_database()

	def clear_queue(self) :
		for lane in (Queue().high_priority_queue, Queue().normal_priority_queue, Queue().low_priority_queue) :
			for task in lane :
				task.close()
		Queue().clear()

	def call(self, method, path, body=None, token: str | None = TOKEN, query="", client="127.0.0.1") :
		"""Sends one request through the app and returns (status, JSON answer)."""
		headers = [(b"content-type", b"application/json")]
		if token is not None :
			headers.append((b"x-auth-token", token.encode("latin-1")))
		scope = {"type" : "http", "asgi" : {"version" : "3.0"}, "http_version" : "1.1", "method" : method,
		         "scheme" : "http", "path" : path, "raw_path" : path.encode(), "root_path" : "",
		         "query_string" : query.encode(), "headers" : headers, "client" : (client, 1), "server" : ("test", 80)}
		sent = []

		async def receive() :
			return {"type" : "http.request", "body" : b"" if body is None else json.dumps(body).encode(), "more_body" : False}

		async def send(message) :
			sent.append(message)

		asyncio.run(self.app(scope, receive, send))
		answer = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
		return sent[0]["status"], json.loads(answer)

	def stored(self, key) :
		return ConfigTransactions().config_unique_get(GUILD, key)


class TestAuth(ApiTestCase) :

	def assert_refused(self, expected, **kwargs) :
		for method, path, body in NEW_ROUTES :
			with self.subTest(route=f"{method} {path}"), patch.object(ConfigData, "load_guild") as reload :
				status, answer = self.call(method, path, body, **kwargs)
				self.assertEqual(status, expected)
				self.assertEqual(set(answer), {"detail"}, "nothing about the server in the answer")
				reload.assert_not_called()
				self.assertTrue(Queue().empty())
		self.assertIsNone(self.stored(FORUMS_KEY))

	def test_missing_token_is_refused(self) :
		self.assert_refused(401, token=None)
		self.assert_refused(401, token="")

	def test_wrong_token_is_refused(self) :
		self.assert_refused(403, token="wrong")
		self.assert_refused(403, token="t\u00e9st")

	def test_everything_is_refused_while_no_token_is_set(self) :
		with patch.object(Auth, "_TOKEN", None) :
			self.assert_refused(412, token="anything")

	def test_address_outside_the_whitelist_is_refused(self) :
		self.assert_refused(403, client="203.0.113.5")

	def test_the_list_above_covers_every_route(self) :
		"""A route added to these routers later has to join the list, and so the token tests."""
		known = {(m, p.replace(str(GUILD), "{guildid}")) for m, p, _ in NEW_ROUTES}
		known |= {("GET", "/status"), ("GET", "/sentry-debug"), ("PUT", "/premium/update")}
		routes = {(method, route.path) for name in ("status_router", "sentry_router", "premium_router", "config_router",
		                                            "modules_router")
		          for route in getattr(api, name).routes for method in route.methods}
		self.assertEqual(routes, known)

	def test_existing_routes_still_work(self) :
		self.assertEqual(self.call("GET", "/status", token=None), (200, {"status" : "ok"}))
		self.assertEqual(self.call("PUT", "/premium/update", [], token=None)[0], 401)
		update = [{"serverId" : GUILD, "premium" : "2030-01-01T00:00:00Z"}]
		self.assertEqual(self.call("PUT", "/premium/update", update), (200, {"message" : "ok"}))
		self.assertEqual(ServerTransactions().get(GUILD).premium.year, 2030)


class TestRefresh(ApiTestCase) :

	def test_a_dashboard_write_is_picked_up(self) :
		self.assertIsNone(ConfigData().get_key(GUILD, ConfigMapping.AUTOMOD_LOG))
		ConfigTransactions().config_unique_add(GUILD, ConfigMapping.AUTOMOD_LOG, 55)
		self.assertIsNone(ConfigData().get_key(GUILD, ConfigMapping.AUTOMOD_LOG), "still cached")
		self.assertEqual(self.call("POST", f"/config/refresh/{GUILD}")[0], 200)
		self.assertEqual(ConfigData().get_key(GUILD, ConfigMapping.AUTOMOD_LOG), 55)

	def test_invalid_server_id(self) :
		self.assertEqual(self.call("POST", "/config/refresh/abc")[0], 422)


class TestAutoSetup(ApiTestCase) :

	def test_says_it_is_not_available(self) :
		status, answer = self.call("POST", f"/config/{GUILD}/autosetup")
		self.assertEqual(status, 501)
		self.assertIn("Nothing was changed", answer["detail"])
		self.assertTrue(Queue().empty())

	def test_unknown_server(self) :
		self.assertEqual(self.call("POST", f"/config/{ELSEWHERE}/autosetup")[0], 404)


class TestPermissions(ApiTestCase) :

	def test_audit_names_what_is_missing(self) :
		self.permissions.manage_threads = False
		status, answer = self.call("GET", f"/config/{GUILD}/permissions")
		self.assertEqual(status, 200)
		self.assertEqual(answer["guild"], {"id" : str(GUILD), "name" : "Test server"})
		self.assertFalse(answer["server"]["ok"])
		self.assertEqual([perm["label"] for perm in answer["server"]["missing"]], ["Manage Threads"])

	def test_audit_is_the_whole_check(self) :
		_, answer = self.call("GET", f"/config/{GUILD}/permissions")
		self.assertTrue(answer["complete"] and answer["ok"] and answer["server"]["ok"])
		self.assertTrue(answer["channels"]["ok"] and answer["roles"]["ok"])

	def test_audit_is_for_whoever_is_looking(self) :
		with patch.object(configsetup, "audit_permissions", return_value={}) as audit :
			self.call("GET", f"/config/{GUILD}/permissions", query="user_id=77")
			self.call("GET", f"/config/{GUILD}/permissions")
		self.assertEqual([call.args for call in audit.call_args_list], [(self.guild, 77), (self.guild, None)])

	def test_check_is_queued(self) :
		with patch.object(configsetup, "check_and_report", AsyncMock(return_value=True)) as check :
			status, answer = self.call("POST", f"/config/{GUILD}/permissioncheck")
			self.assertEqual(status, 200)
			self.assertIn("queued", answer["message"])
			self.assertEqual(len(Queue().high_priority_queue), 1)
			asyncio.run(Queue().start())
		check.assert_awaited_once_with(self.guild)

	def test_unknown_server(self) :
		self.assertEqual(self.call("GET", f"/config/{ELSEWHERE}/permissions")[0], 404)
		self.assertEqual(self.call("POST", f"/config/{ELSEWHERE}/permissioncheck"), (200, {"message" : "Guild not found"}))
		self.assertTrue(Queue().empty())

	def test_server_without_data_is_not_checked(self) :
		"""During a Discord outage the check can't run, so it must not answer as if it did."""
		for guild in (SimpleNamespace(id=GUILD, unavailable=True, me=self.guild.me),
		              SimpleNamespace(id=GUILD, unavailable=False, me=None)) :
			self.guild = guild
			self.assertEqual(self.call("GET", f"/config/{GUILD}/permissions")[0], 503)
			self.assertEqual(self.call("POST", f"/config/{GUILD}/permissioncheck")[0], 503)
		self.assertTrue(Queue().empty())


class TestChangeLog(ApiTestCase) :

	def log(self, changes, query="") :
		"""Posts changes, runs the queue and returns (status, what log_change was called with)."""
		with patch.object(ConfigUtils, "log_change", AsyncMock()) as log :
			status, _ = self.call("POST", f"/config/{GUILD}/changes/log", changes, query=query)
			self.assertEqual(len(Queue().low_priority_queue), 1)
			asyncio.run(Queue().start())
		return status, log.await_args.args

	def test_changes_are_logged_with_the_name(self) :
		status, args = self.log({"AUTOMOD_LOG" : 55, "CLEANUP_LOG" : None, "PING_ON_THREAD" : False}, "user_name=Sam%20B")
		self.assertEqual(status, 200)
		self.assertEqual(args, (self.guild, {"AUTOMOD_LOG" : "55", "CLEANUP_LOG" : None, "PING_ON_THREAD" : "False"}, "Sam B"))

	def test_text_from_the_website_cannot_ping_or_leave_the_code_block(self) :
		_, (_, changes, name) = self.log({"KEY" : "``` @everyone"}, "user_name=%40everyone%0A%23%20hi")
		for text in (changes["KEY"], name) :
			self.assertNotIn("@everyone", text)
		self.assertNotIn("`", changes["KEY"])
		self.assertNotIn("\n", name)

	def test_config_is_reloaded_first(self) :
		ConfigData().load_guild(GUILD)
		ConfigTransactions().config_unique_add(GUILD, ConfigMapping.LOG_CHANGES, "ENABLED")
		self.assertFalse(ConfigData().get_toggle(GUILD, ConfigMapping.LOG_CHANGES))
		self.log({"LOG_CONFIG_CHANGES" : "ENABLED"})
		self.assertTrue(ConfigData().get_toggle(GUILD, ConfigMapping.LOG_CHANGES))

	def test_nothing_to_log(self) :
		self.assertEqual(self.call("POST", f"/config/{GUILD}/changes/log", {}), (200, {"message" : "No changes to log"}))
		self.assertEqual(self.call("POST", f"/config/{ELSEWHERE}/changes/log", {"A" : 1}),
		                 (200, {"message" : "Guild not found"}))
		self.assertEqual(self.call("POST", f"/config/{GUILD}/changes/log", ["A"])[0], 422)
		self.assertTrue(Queue().empty())


class TestPing(ApiTestCase) :

	def test_reports_the_database_and_the_queue(self) :
		async def task() :
			pass

		Queue().add(task(), priority=0)
		self.assertEqual(self.call("POST", "/ping"), (200, {"status" : "alive", "high_priority_queue" : 0,
		                                                    "normal_priority_queue" : 0, "low_priority_queue" : 1}))

	def test_database_down(self) :
		with patch.object(DatabaseTransactions, "createsession", side_effect=OSError("down")), \
				self.assertLogs(level="ERROR") :
			status, answer = self.call("POST", "/ping")
		self.assertEqual((status, answer["status"]), (200, "error"))


class TestModules(ApiTestCase) :

	def states(self, answer) :
		return {module["name"] : module["enabled"] for module in answer["modules"]}

	def test_lists_every_module(self) :
		status, answer = self.call("GET", f"/modules/{GUILD}")
		self.assertEqual(status, 200)
		self.assertEqual(self.states(answer), {name : name == "CORE" for name in Modules.REGISTRY})

	def test_switch_on_and_off_is_saved_and_logged(self) :
		for enabled, stored, logged in ((True, "ENABLED", "ON"), (False, "DISABLED", "OFF")) :
			with patch.object(ConfigUtils, "log_change", AsyncMock()) as log :
				status, answer = self.call("PUT", f"/modules/{GUILD}", {"forums" : enabled}, query="user_name=Sam")
				asyncio.run(Queue().start())
			self.assertEqual(status, 200)
			self.assertEqual(self.states(answer)["FORUMS"], enabled)
			self.assertEqual(Modules.is_enabled(GUILD, Modules.FORUMS), enabled)
			self.assertEqual(self.stored(FORUMS_KEY), stored)
			log.assert_awaited_once_with(self.guild, {FORUMS_KEY : logged}, "Sam")

	def test_no_change_is_not_logged(self) :
		self.assertEqual(self.call("PUT", f"/modules/{GUILD}", {"FORUMS" : False})[0], 200)
		self.assertTrue(Queue().empty())

	def test_refused_switches_write_nothing(self) :
		for body in ({"FORUMS" : True, "CORE" : False}, {"FORUMS" : True, "NOPE" : True}, {"FORUMS" : "yes"}, ["FORUMS"]) :
			with self.subTest(body=body) :
				self.assertEqual(self.call("PUT", f"/modules/{GUILD}", body)[0], 422)
				self.assertIsNone(self.stored(FORUMS_KEY))
		self.assertTrue(Queue().empty())

	def test_a_failed_write_is_not_reported_as_saved(self) :
		with patch.object(Modules, "set_enabled"), self.assertLogs(level="ERROR") :
			status, answer = self.call("PUT", f"/modules/{GUILD}", {"FORUMS" : True})
		self.assertEqual(status, 500)
		self.assertIn("FORUMS", answer["detail"])
		self.assertTrue(Queue().empty())

	def test_unknown_server(self) :
		self.assertEqual(self.call("GET", f"/modules/{ELSEWHERE}")[0], 404)
		self.assertEqual(self.call("PUT", f"/modules/{ELSEWHERE}", {"FORUMS" : True})[0], 404)


if __name__ == "__main__" :
	unittest.main()
