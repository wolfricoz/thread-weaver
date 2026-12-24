"""Tests for the phishing feed and rule (classes/automod/PhishingFeed.py, rules/Phishing.py, overhaul item 03-6).

The lists come from a fake server on this machine; no real feed is contacted.
"""
import json
import os
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from discord.ext.tasks import Loop

from tests.test_modules.automod_helpers import AutomodTestCase, GUILD

from classes.automod import Engine, PhishingFeed, Rules
from classes.automod.rules import TYPES
from tasks.PhishingFeedTask import PhishingFeedTask


class FeedTestCase(AutomodTestCase) :

	async def asyncSetUp(self) :
		patch.dict(PhishingFeed._lists, clear=True).start()
		self.answers = {"/list" : (200, "evil.example\nscam.example\n")}
		self.asked = 0
		app = web.Application()
		app.router.add_get("/{name}", self.answer)
		self.server = TestServer(app)
		await self.server.start_server()
		self.addAsyncCleanup(self.server.close)
		self.use("/list")

	async def answer(self, request) :
		self.asked += 1
		status, body = self.answers[request.path]
		return web.Response(status=status, text=body)

	def use(self, *paths) :
		patch.dict(os.environ, {"PHISHING_FEED_URLS" : " , ".join(str(self.server.make_url(path)) for path in paths)}).start()


class TestFeed(FeedTestCase) :

	async def test_fetch_and_match(self) :
		self.assertTrue(await PhishingFeed.refresh())
		self.assertEqual(PhishingFeed.match("www.evil.example"), "evil.example")
		for fine in ("notevil.example", "example", "evil.example.org", "") :
			self.assertIsNone(PhishingFeed.match(fine))

	async def test_a_failed_fetch_keeps_the_last_list(self) :
		await PhishingFeed.refresh()
		for status, body in ((500, "other.example"), (200, ""), (200, "<html>maintenance</html>"), (200, "{broken"),
		                     (200, '{"message": "gone"}'), (200, "x" * 200)) :
			self.answers["/list"] = (status, body)
			with self.subTest(body[:20]), patch.object(PhishingFeed, "MAX_BYTES", 100), self.assertLogs(level="WARNING") as logs :
				self.assertFalse(await PhishingFeed.refresh())
				self.assertIsNotNone(PhishingFeed.match("evil.example"))
				self.assertNotIn("/list", "".join(logs.output), "an address can hold a key")
		await self.server.close()
		with self.assertLogs(level="WARNING") :
			self.assertFalse(await PhishingFeed.refresh())
		self.assertIsNotNone(PhishingFeed.match("evil.example"))

	async def test_a_refresh_replaces_the_list(self) :
		await PhishingFeed.refresh()
		self.answers["/list"] = (200, "new.example")
		await PhishingFeed.refresh()
		self.assertEqual((PhishingFeed.match("evil.example"), PhishingFeed.match("new.example")), (None, "new.example"))

	async def test_several_lists(self) :
		self.answers |= {"/json" : (200, '["json.example"]'), "/down" : (404, "")}
		self.use("/list", "/json", "/down")
		with self.assertLogs(level="WARNING") :
			self.assertFalse(await PhishingFeed.refresh())
		self.assertTrue(PhishingFeed.match("evil.example") and PhishingFeed.match("json.example"))
		self.use("/json")
		await PhishingFeed.refresh()
		self.assertIsNone(PhishingFeed.match("evil.example"), "a list that is no longer configured")

	async def test_without_a_list_nothing_is_asked(self) :
		with patch.dict(os.environ, {"PHISHING_FEED_URLS" : ""}), patch.object(PhishingFeed.aiohttp, "ClientSession") as session :
			self.assertTrue(await PhishingFeed.refresh())
			session.assert_not_called()
			with patch.object(Loop, "start") as start :
				PhishingFeedTask(None)
			start.assert_not_called()

	def test_formats(self) :
		for text in ("# list\nEVIL.example # why\n\n! note\nhttps://b.example/\n", "0.0.0.0 evil.example\n127.0.0.1 b.example\n0.0.0.0 0.0.0.0",
		             "*.evil.example\r\nb.example", json.dumps(["evil.example", "b.example", 5, None]),
		             "\ufeff" + json.dumps({"updated" : "x.example", "domains" : ["evil.example", "b.example"]})) :
			with self.subTest(text) :
				self.assertEqual(PhishingFeed.parse(text.encode()), {"evil.example", "b.example"})

	def test_ordinary_domains_are_never_taken(self) :
		text = "evil.example\ndiscord.com\npages.dev\nscam.pages.dev\nhttps://docs.google.com/forms/1\nlocalhost\nco.uk"
		self.assertEqual(PhishingFeed.parse(text.encode()), {"evil.example", "scam.pages.dev"})
		with self.assertRaises(ValueError) :
			PhishingFeed.parse(b"discord.com")

	async def test_every_hour(self) :
		self.assertEqual(PhishingFeedTask.refresh.hours, 1)
		with patch.object(Loop, "start") as start :
			task = PhishingFeedTask(None)
		start.assert_called_once()
		await task.refresh.coro(task)
		self.assertEqual(self.asked, 1)
		with patch.object(PhishingFeed, "refresh", AsyncMock(side_effect=RuntimeError)), self.assertLogs(level="ERROR") :
			await task.refresh.coro(task)


class TestRule(FeedTestCase) :

	async def asyncSetUp(self) :
		await super().asyncSetUp()
		await PhishingFeed.refresh()

	async def test_by_default_deleted_with_a_timeout(self) :
		Rules.add(GUILD, "phishing")
		self.assertTrue(await self.removes("free https://login.evil.example/x"))
		self.last.delete.assert_awaited_once()
		case, = self.cases()
		self.assertEqual((case.type, case.duration, case.evidence), ("timeout", timedelta(days=1).total_seconds(), "evil.example"))
		self.assertEqual(len(self.logged), 1)

	async def test_what_is_caught(self) :
		self.add("phishing", allowed=["scam.example"])
		for text, removed in (("evil.example", True), ("[a](https://evil.example)", True), ("https://scam.example", False),
		                      ("https://good.example", False), ("evil example", False)) :
			with self.subTest(text) :
				self.assertEqual(await self.removes(text), removed)
		self.assertIn("phishing", await Engine.text_problem(self.member, "https://evil.example"))

	async def test_staff_hear_that_there_is_no_list(self) :
		self.assertEqual(TYPES["phishing"].warning(), "")
		PhishingFeed._lists.clear()
		self.assertIn("no list", TYPES["phishing"].warning())
		self.add("phishing")
		self.assertFalse(await self.removes("https://evil.example"))


if __name__ == "__main__" :
	unittest.main()
