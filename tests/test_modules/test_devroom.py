"""Notices with personal data go to the staff-only AUDIT channel, never the public DEVCHANNEL (#status)."""
import os
import unittest
from unittest import mock

from classes.support.devroom import notify_audit, notify_dev


def make_bot(cached=None) :
	bot = mock.MagicMock()
	bot.get_channel.return_value = cached
	bot.fetch_channel = mock.AsyncMock(return_value=None)
	return bot


def channel() :
	return mock.MagicMock(send=mock.AsyncMock())


class TestDevRoom(unittest.IsolatedAsyncioTestCase) :

	async def test_audit_notice_goes_to_the_audit_channel(self) :
		cached = channel()
		bot = make_bot(cached)
		with mock.patch.dict(os.environ, {"DEVCHANNEL" : "123", "AUDIT" : "456"}) :
			await notify_audit(bot, "Guild: `x(1)` Owner: `y(2)`")
		bot.get_channel.assert_called_once_with(456)
		cached.send.assert_awaited_once_with("Guild: `x(1)` Owner: `y(2)`")

	async def test_dev_notice_goes_to_the_dev_channel(self) :
		cached = channel()
		bot = make_bot(cached)
		with mock.patch.dict(os.environ, {"DEVCHANNEL" : "123", "AUDIT" : "456"}) :
			await notify_dev(bot, "Community Weaver is now in 5 servers!")
		bot.get_channel.assert_called_once_with(123)

	async def test_unset_audit_channel_never_falls_back_to_dev(self) :
		cached = channel()
		bot = make_bot(cached)
		with mock.patch.dict(os.environ, {"DEVCHANNEL" : "123", "AUDIT" : ""}), \
				mock.patch("classes.support.devroom.logging") :
			await notify_audit(bot, "Guild: `x(1)`")
		bot.get_channel.assert_not_called()
		cached.send.assert_not_awaited()

	async def test_audit_notice_can_carry_a_file(self) :
		cached = channel()
		attachment = mock.MagicMock()
		with mock.patch.dict(os.environ, {"AUDIT" : "456"}) :
			await notify_audit(make_bot(cached), "error header", file=attachment)
		cached.send.assert_awaited_once_with("error header", file=attachment)

	async def test_failed_send_does_not_raise(self) :
		cached = channel()
		cached.send.side_effect = RuntimeError("Missing Access")
		with mock.patch.dict(os.environ, {"AUDIT" : "456"}), mock.patch("classes.support.devroom.logging") :
			self.assertIsNone(await notify_audit(make_bot(cached), "x"))
