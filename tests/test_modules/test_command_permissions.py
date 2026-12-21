"""Tests for who may run and confirm the commands that change or delete something.

/forum purge needs Manage Server, /dev reload is for the bot owner, and only the person who ran a command can
press its confirm buttons. Discord is stubbed.
"""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

from database.database import create_bot_database

# Importing the cogs runs AccessControl(), which reads the staff table.
create_bot_database()

from modules.Dev import Dev  # noqa: E402
from modules.Forums import Forums  # noqa: E402
from views.buttons.ConfirmButtons import ConfirmButtons  # noqa: E402

OWNER, OTHER = 1, 2


def make_interaction(user_id=OWNER, **permissions) :
	return SimpleNamespace(data={}, user=SimpleNamespace(id=user_id), permissions=discord.Permissions(**permissions),
	                       response=SimpleNamespace(send_message=AsyncMock()), message=SimpleNamespace(edit=AsyncMock()))


class TestCommandChecks(unittest.TestCase) :

	def test_purge_needs_manage_guild(self) :
		check, = Forums.purge.checks
		self.assertTrue(check(make_interaction(manage_guild=True)))
		with self.assertRaises(app_commands.MissingPermissions) as error :
			check(make_interaction(manage_messages=True, manage_channels=True))
		self.assertEqual(error.exception.missing_permissions, ["manage_guild"])

	def test_reload_is_for_the_bot_owner(self) :
		check, = Dev.reload_env.checks
		with patch.dict(os.environ, {"OWNER" : str(OWNER)}) :
			self.assertTrue(check(make_interaction(OWNER)))
			self.assertFalse(check(make_interaction(OTHER, administrator=True)))


class TestConfirmButtons(unittest.IsolatedAsyncioTestCase) :

	async def ask(self) :
		"""Sends a confirmation as OWNER; returns the view and the task that waits for the answer."""
		view = ConfirmButtons()
		waiting = asyncio.create_task(view.send_confirmation(make_interaction(OWNER), "Sure?"))
		await asyncio.sleep(0)
		return view, waiting

	async def test_someone_else_cannot_confirm(self) :
		view, waiting = await self.ask()
		other = make_interaction(OTHER, administrator=True)
		await view._scheduled_task(view.Confirm, other)  # what discord.py runs on a click
		self.assertIsNone(view.result)
		self.assertFalse(view.is_finished())
		other.response.send_message.assert_awaited_once()
		self.assertTrue(other.response.send_message.await_args.kwargs["ephemeral"])
		view.stop()
		self.assertIsNone(await waiting)

	async def test_the_invoker_can_confirm(self) :
		view, waiting = await self.ask()
		await view._scheduled_task(view.Confirm, make_interaction(OWNER))
		self.assertTrue(await asyncio.wait_for(waiting, 1))

	async def test_the_invoker_can_cancel(self) :
		view, waiting = await self.ask()
		await view._scheduled_task(view.Cancel, make_interaction(OWNER))
		self.assertFalse(await asyncio.wait_for(waiting, 1))

	async def test_purge_deletes_nothing_when_cancelled(self) :
		forum = MagicMock(spec=discord.ForumChannel, threads=[MagicMock()])
		with patch.object(ConfirmButtons, "send_confirmation", AsyncMock(return_value=False)), \
				patch("modules.Forums.Queue") as queue :
			await Forums.purge.callback(MagicMock(), make_interaction(OWNER), forum)
		queue.assert_not_called()
		forum.threads[0].delete.assert_not_called()


if __name__ == "__main__" :
	unittest.main()
