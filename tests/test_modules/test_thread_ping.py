"""Tests for the new-thread ping (listeners/ThreadAutoMod.py): it mentions the role set with /config roles."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database

# Importing the listener runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.kernel.ConfigData import ConfigData  # noqa: E402
from listeners.ThreadAutoMod import ThreadAutoMod  # noqa: E402

ROLE = 123456789012345678


class TestThreadPing(unittest.IsolatedAsyncioTestCase) :

	async def ping_text(self, role) -> str :
		"""The message posted for a new thread when `role` is the configured role id (0 is none)."""
		thread = SimpleNamespace(name="Help", type=discord.ChannelType.public_thread, guild=SimpleNamespace(id=1),
		                         owner=SimpleNamespace(mention="<@5>"), parent=SimpleNamespace(mention="<#6>"))
		with patch.multiple(ConfigData, is_ignored=MagicMock(return_value=False), get_toggle=MagicMock(return_value=True),
		                    get_channel=AsyncMock(), get_key=MagicMock(return_value=role)), \
				patch("listeners.ThreadAutoMod.send_message", AsyncMock()) as send :
			await ThreadAutoMod(MagicMock()).on_thread_create(thread)
		return send.await_args.args[1]

	async def test_pings_the_role(self) :
		self.assertEqual(await self.ping_text(ROLE), f"<@&{ROLE}>\n`Help` created by <@5> in <#6>")

	async def test_no_ping_without_a_role(self) :
		self.assertEqual(await self.ping_text(0), "`Help` created by <@5> in <#6>")


if __name__ == "__main__" :
	unittest.main()
