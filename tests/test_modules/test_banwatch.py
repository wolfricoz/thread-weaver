"""Tests for the ban count from Banwatch (classes/banwatch.py, overhaul item 15-5). Based on AgeVerifier's test. Nothing
here makes a real call: aiohttp's session is replaced.
"""
import asyncio
import os
import unittest
from unittest.mock import patch

from classes import banwatch
from classes.banwatch import BanWatch
from classes.sentry_privacy import scrub_breadcrumb

USER = 123456789012345678
SETTINGS = {"BANWATCH_URL" : "https://banwatch.test/", "BANWATCH_TOKEN" : "a-token"}


class FakeSession :
	"""Stands in for aiohttp.ClientSession: remembers what was asked and gives one answer."""

	def __init__(self) :
		self.asked, self.options = [], {}
		self.status, self.answer, self.error, self.slow = 200, {"bans" : 2}, None, False

	def __call__(self, **options) :
		self.options = options
		return self

	async def __aenter__(self) :
		return self

	async def __aexit__(self, *_) :
		return False

	def get(self, address, **options) :
		self.asked.append((address, options))
		return FakeResponse(self)


class FakeResponse :
	"""The answer of a FakeSession."""

	def __init__(self, session) :
		self.session, self.status = session, session.status

	async def __aenter__(self) :
		if self.session.slow :
			raise asyncio.TimeoutError
		if self.session.error :
			raise self.session.error
		return self

	async def __aexit__(self, *_) :
		return False

	async def json(self) :
		if isinstance(self.session.answer, Exception) :
			raise self.session.answer
		return self.session.answer


class BanwatchCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		banwatch.reset()
		self.addCleanup(banwatch.reset)
		self.session = FakeSession()
		for patcher in (patch.dict(os.environ, SETTINGS), patch("classes.banwatch.aiohttp.ClientSession", self.session)) :
			patcher.start()
			self.addCleanup(patcher.stop)


class TestBanwatch(BanwatchCase) :

	async def test_what_is_asked(self) :
		self.assertEqual(await BanWatch().fetchBanCount(USER), 2)
		(address, options), = self.session.asked
		self.assertEqual(address, f"https://banwatch.test/bans/count/{USER}")
		self.assertEqual(options, {"headers" : {"X-Auth-Token" : "a-token"}, "allow_redirects" : False})
		self.assertLessEqual(self.session.options["timeout"].total, 5)

	async def test_nothing_is_asked_without_an_address_and_a_token(self) :
		for name in SETTINGS :
			with patch.dict(os.environ) :
				del os.environ[name]
				self.assertFalse(BanWatch().connected)
				self.assertIsNone(await BanWatch().fetchBanCount(USER))
		self.assertEqual(self.session.asked, [])

	async def test_answers(self) :
		for answer, expected in (({"bans" : 0}, 0), ({"bans" : 7}, 7), ('{"bans": 3}', 3), ({"bans" : -1}, None), ({"bans" : True}, None),
		                         ({"bans" : "4"}, None), ({}, None), ([], None), (None, None), ("no json", None),
		                         (ValueError("no json"), None)) :
			with self.subTest(str(answer)) :
				banwatch.reset()
				self.session.answer = answer
				self.assertEqual(await BanWatch().fetchBanCount(USER), expected)

	async def test_an_outage_is_not_known_and_names_nobody(self) :
		for change in ({"status" : 500}, {"status" : 404}, {"status" : 403}, {"status" : 302}, {"slow" : True},
		               {"error" : OSError(f"https://banwatch.test/bans/count/{USER} is down")}) :
			with self.subTest(str(change)), self.assertLogs(level="DEBUG") as logs, patch.multiple(self.session, **change) :
				banwatch.reset()
				self.assertIsNone(await BanWatch().fetchBanCount(USER))
				self.assertNotIn(str(USER), "".join(logs.output))
				self.assertNotIn("a-token", "".join(logs.output))

	async def test_asking_twice_calls_once(self) :
		for _ in range(2) :
			self.assertEqual(await BanWatch().fetchBanCount(USER), 2)
		self.assertEqual(len(self.session.asked), 1)
		self.session.answer = {"bans" : 5}
		self.assertEqual(await BanWatch().fetchBanCount(USER + 1), 5, "someone else")
		self.assertEqual(len(self.session.asked), 2)

	async def test_answers_are_forgotten_by_themselves(self) :
		with patch.object(banwatch, "KEEP_SECONDS", 0), patch.object(banwatch, "KEEP_FAILURE_SECONDS", 0) :
			await BanWatch().fetchBanCount(USER)
			self.session.status = 500
			await BanWatch().fetchBanCount(USER + 1)
			self.assertEqual(banwatch._answers, {USER : 2, USER + 1 : None})
			await asyncio.sleep(0.01)
		self.assertEqual(banwatch._answers, {})

	def test_sentry_doesnt_learn_who_it_was_about(self) :
		crumb = scrub_breadcrumb({"type" : "http", "data" : {"url" : f"https://banwatch.test/bans/count/{USER}"}}, {})
		self.assertEqual(crumb["data"]["url"], "https://banwatch.test/bans/count/[Filtered]")


if __name__ == "__main__" :
	unittest.main()
