"""Tests for similar-post suggestions (classes/discordcontrollers/forum/Similar.py, item 02-3).

New posts show up to 3 relevant links, solved first; duplicate blocking is unchanged.
Runs against the test database; Discord is stubbed.
"""
import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the forum cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.discordcontrollers.forum import AutoMod as automod_module  # noqa: E402
from classes.discordcontrollers.forum import Similar  # noqa: E402
from classes.discordcontrollers.forum.AutoMod import AutoMod, AutoModActions  # noqa: E402
from database.transactions.ForumThreadTransactions import ForumThreadTransactions  # noqa: E402
from database.transactions.ForumTransactions import ForumTransactions  # noqa: E402
from views.forum import PostCompanion  # noqa: E402

GUILD, FORUM = 601, 6010
SOLVED_TAG = SimpleNamespace(id=700, name="Solved")


def run(coro) :
	return asyncio.run(coro)


def make_thread(thread_id, name, content="", tags=(), owner=None) :
	thread = MagicMock(spec=discord.Thread)
	thread.id = thread_id
	thread.name = name
	thread.owner = owner
	thread.guild = SimpleNamespace(id=GUILD)
	thread.jump_url = f"https://discord.com/channels/{GUILD}/{thread_id}"
	thread.applied_tags = list(tags)
	thread.starter_message = SimpleNamespace(content=content) if content else None
	thread.fetch_message = AsyncMock(return_value=SimpleNamespace(content=content, jump_url=thread.jump_url))
	return thread


def make_forum(active, archived=()) :
	forum = MagicMock(spec=discord.ForumChannel)
	forum.id = FORUM
	forum.threads = list(active)
	forum.available_tags = [SOLVED_TAG]
	forum.get_tag = lambda tag_id : None

	async def archived_threads(limit=None) :
		for thread in archived :
			yield thread

	forum.archived_threads = archived_threads
	for thread in [*active, *archived] :
		thread.parent = forum
	return forum


class SimilarTestCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		ForumTransactions().add(FORUM, GUILD, "Help")
		Similar._cache.clear()

	def tearDown(self) :
		Similar._cache.clear()
		drop_bot_database()


class TestFinding(SimilarTestCase) :

	def test_up_to_three_solved_first(self) :
		new = make_thread(1, "Bot won't start after update")
		others = [
			make_thread(2, "Bot won't start after updates"),
			make_thread(3, "Bot wont start after update", tags=[SOLVED_TAG]),
			make_thread(4, "Bot won't start after the update"),
			make_thread(5, "Bot doesn't start after update"),
			make_thread(6, "How do I change my nickname"),
		]
		ForumThreadTransactions().add(4, GUILD, FORUM, 9)
		ForumThreadTransactions().update(4, solved_at=datetime.now(timezone.utc))
		make_forum([new, *others[:3]], archived=others[3 :])
		found = run(Similar.find_similar(new))
		self.assertEqual(len(found), 3)
		self.assertEqual({s.thread_id for s in found[:2]}, {3, 4}, "solved ones (by tag or by row) first")
		self.assertTrue(all(s.solved for s in found[:2]))
		self.assertNotIn(6, [s.thread_id for s in found])
		self.assertNotIn(1, [s.thread_id for s in found], "never the post itself")

	def test_starter_message_can_make_a_match(self) :
		text = "When I run the setup command the bot replies with an error about missing permissions"
		new = make_thread(1, "Help please", content=text)
		other = make_thread(2, "Setup error", content=text + ".")
		make_forum([new, other])
		self.assertEqual([s.thread_id for s in run(Similar.find_similar(new))], [2])

	def test_nothing_similar(self) :
		new = make_thread(1, "Bot won't start")
		make_forum([new, make_thread(2, "Favourite colours thread")])
		self.assertEqual(run(Similar.find_similar(new)), [])
		self.assertIsNone(Similar.render([]))


class TestSection(SimilarTestCase) :

	def test_renders_links_and_caches(self) :
		new = make_thread(1, "Bot won't start after update")
		other = make_thread(2, "Bot won't start after [update]", tags=[SOLVED_TAG])
		make_forum([new, other])
		context = PostCompanion.CompanionContext(new, SimpleNamespace())
		text = run(Similar.section(context))
		self.assertIn("**Similar posts:**", text)
		self.assertIn(f"✅ [Bot won't start after (update)]({other.jump_url}) (solved)", text)
		other.name = "renamed"
		self.assertEqual(run(Similar.section(context)), text, "a rebuild reuses the first search")

	def test_titles_cant_ping(self) :
		text = Similar.render([Similar.Suggestion(2, "@everyone help <@&123456789012345678>", "https://x", 0.9, False)])
		self.assertNotIn("@everyone", text)
		self.assertNotIn("<@&123456789012345678>", text)

	def test_registered_on_the_companion(self) :
		self.assertIs(PostCompanion._sections["similar"].build, Similar.section)


class TestDuplicateBlockingUnchanged(SimilarTestCase) :

	def test_same_owner_copy_is_still_blocked(self) :
		self.assertEqual(automod_module.DUPLICATE_THRESHOLD, 0.7)
		ForumTransactions().update(FORUM, duplicates=False)
		text = "My bot crashes every time I open the settings page on mobile"
		owner = SimpleNamespace(id=5)
		new = make_thread(1, "Crash", content=text, owner=owner)
		old = make_thread(2, "Crash again", content=text, owner=owner)
		forum = make_forum([new, old])
		message = SimpleNamespace(id=1, content=text)
		action, reason = run(AutoMod().check_duplicate(message, new, forum))
		self.assertEqual(action, AutoModActions.DUPLICATE)
		self.assertIn(old.jump_url, reason)

	def test_other_owners_are_not_blocked(self) :
		ForumTransactions().update(FORUM, duplicates=False)
		text = "My bot crashes every time I open the settings page on mobile"
		new = make_thread(1, "Crash", content=text, owner=SimpleNamespace(id=5))
		old = make_thread(2, "Crash", content=text, owner=SimpleNamespace(id=6))
		forum = make_forum([new, old])
		self.assertEqual(run(AutoMod().check_duplicate(SimpleNamespace(id=1, content=text), new, forum)), (None, None))


if __name__ == "__main__" :
	unittest.main()
