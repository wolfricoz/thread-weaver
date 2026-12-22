"""Tests for the voice log (listeners/VoiceLogs.py, overhaul item 04-5): joins, leaves and moves, each once."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import discord

from listeners import VoiceLogs as voice
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_log_router as base

LOBBY, STAGE, MEMBER = 1601, 1602, 7401


class TestVoiceLogs(base.LogTestCase) :

	def setUp(self) :
		super().setUp()
		self.switch()
		self.set(ConfigMapping.LOG_VOICE_CHANNEL, base.OWN)
		self.lobby = MagicMock(spec=discord.VoiceChannel, id=LOBBY, category_id=None)
		self.stage = MagicMock(spec=discord.StageChannel, id=STAGE, category_id=None)
		self.member = MagicMock(spec=discord.Member, id=MEMBER, mention=f"<@{MEMBER}>", roles=[], guild=self.guild)

	async def move(self, before, after, **state) -> list[str] :
		already = len(self.sent(base.OWN))
		await voice.VoiceLogs(bot=None).on_voice_state_update(
			self.member, SimpleNamespace(channel=before), SimpleNamespace(channel=after, **state))
		await self.drain()
		return self.sent(base.OWN)[already :]

	async def test_join_leave_and_move(self) :
		for before, after, expected in ((None, self.lobby, f"**joined** <#{LOBBY}>"),
		                                (self.lobby, self.stage, f"**moved** from <#{LOBBY}> to <#{STAGE}>"),
		                                (self.stage, None, f"**left** <#{STAGE}>")) :
			text, = await self.move(before, after)
			self.assertIn(expected, text)
			self.assertIn(f"<@{MEMBER}>", text)

	async def test_muting_is_not_logged(self) :
		self.assertEqual(await self.move(self.lobby, self.lobby, self_mute=True), [])

	async def test_an_ignored_channel_counts_as_none(self) :
		self.set(ConfigMapping.LOG_IGNORED_CHANNELS, STAGE)
		self.assertEqual(await self.move(None, self.stage), [])
		self.assertIn("**joined**", (await self.move(self.stage, self.lobby))[0])
		text, = await self.move(self.lobby, self.stage)
		self.assertIn("**left**", text)
		self.assertNotIn(str(STAGE), text)

	async def test_ignored_members(self) :
		self.set(ConfigMapping.LOG_IGNORED_USERS, MEMBER)
		self.assertEqual(await self.move(None, self.lobby), [])

	async def test_nothing_is_done_while_the_module_is_off(self) :
		self.switch(False)
		with patch.object(voice, "LogRouter") as router :
			await self.move(None, self.lobby)
		router.wants.assert_not_called()
		router.post.assert_not_called()


if __name__ == "__main__" :
	unittest.main()
