"""Tests of /forum recover: it opens the archived posts of the forum that was picked, and does nothing else.

Runs against the test database; Discord is stubbed.
"""
import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.kernel.ConfigData import ConfigData  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from modules.Forums import Forums  # noqa: E402

GUILD, FORUM, CLOSED, QUIET, OPEN = 1001, 10010, 100100, 100101, 100102
QUEUE = "classes.discordcontrollers.forum.ForumTaskActions.Queue"


def make_post(post_id, archived=True) :
	return MagicMock(spec=discord.Thread, id=post_id, archived=archived, edit=AsyncMock(), delete=AsyncMock())


class TestForumRecover(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "help")
		self.posts = ForumThreadTransactions()
		self.posts.add(CLOSED, GUILD, FORUM, 1)
		self.posts.update(CLOSED, closed_at=datetime.now(timezone.utc))
		self.config = {"RESTORE_ARCHIVED" : "DISABLED"}
		patcher = patch.dict(ConfigData().data, {str(GUILD) : self.config})
		patcher.start()
		self.addCleanup(patcher.stop)
		self.archived = [make_post(CLOSED), make_post(QUIET), make_post(OPEN, archived=False)]
		self.guild = SimpleNamespace(id=GUILD, name="G", threads=[], me=object(), channels=[])

	def tearDown(self) :
		drop_bot_database()

	def recover(self, permissions=None) :
		"""Runs the command on a forum called "help"; returns the answer and the IDs of the posts it opened."""
		async def archived_threads(limit=100) :
			for post in self.archived[:limit] :
				yield post

		if permissions is None :
			permissions = discord.Permissions(view_channel=True, read_message_history=True, manage_threads=True)
		forum = MagicMock(spec=discord.ForumChannel, id=FORUM, guild=self.guild, mention="#help", threads=[])
		forum.name, forum.archived_threads = "help", archived_threads
		forum.permissions_for = lambda member : permissions
		self.guild.channels = [forum]
		interaction = MagicMock(guild=self.guild)
		interaction.response.defer, interaction.response.send_message = AsyncMock(), AsyncMock()
		interaction.followup.send = AsyncMock()

		async def run() :
			with patch(QUEUE) as queue :
				await Forums.recover.callback(MagicMock(), interaction, forum)
				for call in queue.return_value.add.call_args_list :
					await call.args[0]

		asyncio.run(run())
		sent = interaction.followup.send.call_args or interaction.response.send_message.call_args
		self.assertTrue(sent.kwargs["ephemeral"])
		for post in self.archived :
			post.delete.assert_not_called()
		return sent.args[0], [post.id for post in self.archived if post.edit.called]

	def test_opens_the_posts_of_the_forum_you_pick(self) :
		"""It used to look only at forums with "search" in their name. It also works while RESTORE_ARCHIVED is off."""
		text, opened = self.recover()
		self.assertEqual(opened, [QUIET])
		self.archived[1].edit.assert_awaited_once_with(archived=False)
		self.assertIn("Opening 1 archived post in #help", text)

	def test_opens_more_than_one_page(self) :
		self.archived = [make_post(200000 + i) for i in range(130)]
		text, opened = self.recover()
		self.assertEqual(len(opened), 130)
		self.assertIn("130 archived posts", text)

	def test_nothing_to_open(self) :
		self.archived = [make_post(CLOSED)]
		text, opened = self.recover()
		self.assertEqual(opened, [])
		self.assertIn("no archived posts", text)

	def test_stops_before_discords_limit(self) :
		self.archived = [make_post(200000 + i) for i in range(5)]
		self.guild.threads = [object()] * 948
		text, opened = self.recover()
		self.assertEqual(len(opened), 2)
		self.assertIn("too many open threads", text)
		self.guild.threads = [object()] * 950
		self.archived = [make_post(QUIET)]
		text, opened = self.recover()
		self.assertEqual(opened, [])
		self.assertNotIn("no archived posts", text)

	def test_missing_permissions(self) :
		text, opened = self.recover(discord.Permissions(view_channel=True, read_message_history=True))
		self.assertEqual(opened, [])
		self.assertIn("Manage Threads", text)

	def test_ignored_forum(self) :
		self.config["IGNORED_CHANNELS"] = str(FORUM)
		text, opened = self.recover()
		self.assertEqual(opened, [])
		self.assertIn("/config ignore", text)


if __name__ == "__main__" :
	unittest.main()
