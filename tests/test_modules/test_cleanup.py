"""Baseline tests for the forum cleanup types (classes/discordcontrollers/forum/ForumTaskActions.py).

They pin today's behaviour before section 02 reworks the cleanup, so the refactor shows what it changes.
Discord objects and the queue are stubbed out; nothing is deleted.
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from classes.discordcontrollers.forum import ForumTaskActions as task_module
from classes.discordcontrollers.forum import RegexCleanup
from classes.discordcontrollers.forum.ForumTaskActions import ForumTask
from data.enums.CleanUpTypes import CleanUpTypes


def days_ago(days) :
	return datetime.now(timezone.utc) - timedelta(days=days)


def make_thread(name="post", owner=None, history=(), first_message_missing=False) :
	thread = MagicMock(spec=discord.Thread)
	thread.id = 500
	thread.name = name
	thread.owner = owner

	def history_fn(limit=None, oldest_first=False, before=None) :
		found = [m for m in history if before is None or m.created_at < before]
		messages = sorted(found, key=lambda m : m.created_at, reverse=not oldest_first)[:limit]

		async def gen() :
			for m in messages :
				yield m

		return gen()

	thread.history = history_fn
	if first_message_missing :
		thread.fetch_message = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "gone"))
	else :
		thread.fetch_message = AsyncMock(return_value=SimpleNamespace(id=500))
	return thread


def message(days_old, content="hi", pinned=False, message_id=None, type=discord.MessageType.default) :
	when = days_ago(days_old)
	return SimpleNamespace(id=message_id or discord.utils.time_snowflake(when), created_at=when, content=content,
	                       author=SimpleNamespace(id=7), pinned=pinned, type=type)


def make_task(cleanups=(), member_ids=(1, 2, 3), member_count=None) :
	"""cleanups: (key, days, extra) tuples, as stored in forum_cleanup."""
	members = [SimpleNamespace(id=i) for i in member_ids]
	guild = SimpleNamespace(id=1, name="Guild", members=members,
	                        member_count=len(members) if member_count is None else member_count)
	forum = SimpleNamespace(guild=guild, threads=[], name="forum",
	                        archived_threads=lambda limit=None : None)
	config = SimpleNamespace(cleanup=[SimpleNamespace(key=k, days=d, extra=e) for k, d, e in cleanups])
	return ForumTask(forum, config, bot=None)


class TestAbandoned(unittest.TestCase) :

	def test_owner_who_left_is_flagged(self) :
		delete, reason = make_task().check_user(SimpleNamespace(id=99, name="gone"))
		self.assertTrue(delete)
		self.assertIn("gone", reason)

	def test_unknown_owner_is_flagged(self) :
		self.assertTrue(make_task().check_user(None)[0])

	def test_member_is_kept(self) :
		self.assertEqual(make_task().check_user(SimpleNamespace(id=2, name="here")), (False, ""))

	def test_incomplete_member_cache_skips_the_check(self) :
		# Fewer than 90% of members cached: nothing is treated as abandoned.
		task = make_task(member_ids=(1, 2, 3), member_count=10)
		self.assertFalse(task.members_reliable)
		self.assertEqual(task.check_user(None), (False, ""))


class TestAgeAndInactivity(unittest.TestCase) :

	def test_old_post_is_flagged_by_its_first_message(self) :
		task = make_task([(CleanUpTypes.OLD, 30, None)])
		thread = make_thread(history=[message(40), message(1)])
		delete, reason = asyncio.run(task.check_age(thread))
		self.assertTrue(delete)
		self.assertIn("30-day age limit", reason)

	def test_young_post_is_kept(self) :
		task = make_task([(CleanUpTypes.OLD, 30, None)])
		self.assertEqual(asyncio.run(task.check_age(make_thread(history=[message(5)]))), (False, ""))

	def test_inactive_post_is_flagged_by_its_last_message(self) :
		task = make_task([(CleanUpTypes.INACTIVITY, 7, None)])
		delete, reason = asyncio.run(task.check_inactivity(make_thread(history=[message(40), message(10)])))
		self.assertTrue(delete)
		self.assertIn("7-day inactivity limit", reason)

	def test_recent_reply_keeps_an_old_post(self) :
		task = make_task([(CleanUpTypes.INACTIVITY, 7, None)])
		self.assertEqual(asyncio.run(task.check_inactivity(make_thread(history=[message(40), message(1)]))),
		                 (False, ""))

	def test_zero_days_means_off(self) :
		task = make_task([(CleanUpTypes.OLD, 0, None), (CleanUpTypes.INACTIVITY, 0, None)])
		thread = make_thread(history=[message(400)])
		self.assertEqual(asyncio.run(task.check_age(thread)), (False, ""))
		self.assertEqual(asyncio.run(task.check_inactivity(thread)), (False, ""))


class TestMissingFirstMessage(unittest.TestCase) :

	def test_missing_starter_message_is_flagged(self) :
		delete, reason = asyncio.run(make_task().check_first_message(make_thread(first_message_missing=True)))
		self.assertTrue(delete)
		self.assertIn("main message was missing", reason)

	def test_present_starter_message_is_kept(self) :
		self.assertEqual(asyncio.run(make_task().check_first_message(make_thread())), (False, ""))


class TestRegex(unittest.TestCase) :

	def test_regex_settings_come_back_as_a_list(self) :
		task = make_task([(CleanUpTypes.REGEX, None, "foo"), (CleanUpTypes.REGEX, None, "bar"),
		                  (CleanUpTypes.OLD, 30, None)])
		regex = task.fetch_cleanup_data(CleanUpTypes.REGEX)
		self.assertEqual([r.extra for r in regex], ["foo", "bar"])
		self.assertEqual(task.fetch_cleanup_data(CleanUpTypes.OLD).days, 30)
		self.assertIsNone(task.fetch_cleanup_data(CleanUpTypes.INACTIVITY))

	def clean(self, cleanups, history) :
		"""Runs the regex check. Returns the IDs of the messages it would delete, per job."""
		jobs = []
		with patch.object(RegexCleanup.CleanupJob, "start", autospec=True,
		                  side_effect=lambda job : jobs.append(
			                  [t.id for bulk in job.bulks for t in bulk] + [t.id for t in job.old])) :
			asyncio.run(make_task(cleanups).check_regex(make_thread(history=history)))
		return jobs

	def test_deletes_only_old_messages_that_match(self) :
		old, older = message(8, "a FOO here"), message(40, "foo")
		history = [message(1, "foo"), message(6, "foo"), message(9, "bar"), old, older]
		self.assertEqual(self.clean([(CleanUpTypes.REGEX, 7, "foo")], history), [[old.id, older.id]])

	def test_opening_pinned_and_undeletable_messages_stay(self) :
		history = [message(9, "foo", message_id=500), message(9, "foo", pinned=True),
		           message(9, "foo", type=discord.MessageType.channel_name_change)]
		self.assertEqual(self.clean([(CleanUpTypes.REGEX, 7, "foo")], history), [])

	def test_nothing_is_deleted_without_days_or_pattern(self) :
		for days, pattern in ((None, "foo"), (0, "foo"), (7, None), (7, "")) :
			self.assertEqual(self.clean([(CleanUpTypes.REGEX, days, pattern)], [message(90, "foo")]), [], (days, pattern))

	def test_a_broken_pattern_deletes_nothing(self) :
		self.assertEqual(self.clean([(CleanUpTypes.REGEX, 7, "foo(")], [message(9, "foo(")]), [])

	def test_a_run_deletes_at_most_so_many(self) :
		history = [message(8 + n / 100, "foo") for n in range(RegexCleanup.PER_RUN + 20)]
		self.assertEqual(len(self.clean([(CleanUpTypes.REGEX, 7, "foo")], history)[0]), RegexCleanup.PER_RUN)

	def test_a_post_that_cannot_be_read_is_skipped(self) :
		thread = make_thread()
		thread.history = MagicMock(side_effect=discord.Forbidden(MagicMock(status=403), "no"))
		asyncio.run(make_task([(CleanUpTypes.REGEX, 7, "foo")]).check_regex(thread))

	def test_the_missing_starter_check_still_runs_after_it(self) :
		task = make_task([(CleanUpTypes.REGEX, 7, "foo"), (CleanUpTypes.MISSING, None, None)])
		thread = make_thread(first_message_missing=True)
		with patch.object(ForumTask, "clean_up_thread", new=AsyncMock()) as clean_up :
			asyncio.run(task.cleanup_forum(thread))
		self.assertTrue(clean_up.await_args.args[1])

	def test_the_job_deletes_in_the_low_lane_and_logs_it_as_a_clean_up(self) :
		async def run() :
			thread = make_thread()
			thread.guild, thread.delete_messages = MagicMock(), AsyncMock()
			lanes, tasks = [], []
			queue = MagicMock()
			queue.return_value.add = lambda task, priority=1 : (lanes.append(priority), tasks.append(task))
			with patch.object(RegexCleanup, "Queue", queue), patch.object(RegexCleanup.LogRouter, "post") as post :
				target = RegexCleanup.Target(discord.utils.time_snowflake(days_ago(8)), SimpleNamespace(id=7))
				RegexCleanup.CleanupJob(thread, [target]).start()
				await tasks[0]
			return lanes, thread.delete_messages.await_args, post.call_args_list

		lanes, deleted, posts = asyncio.run(run())
		self.assertEqual(lanes, [0])
		self.assertEqual(deleted.kwargs["reason"], "Automated Cleanup: regex")
		self.assertEqual(len(posts), 1)
		self.assertIn("Automated clean-up deleted **1** message ", posts[0].args[2].text)


class TestCleanupOrder(unittest.TestCase) :
	"""cleanup_forum stops at the first check that says delete, in a fixed order."""

	def run_cleanup(self, task, thread) :
		calls = []
		with patch.object(ForumTask, "clean_up_thread",
		                  new=AsyncMock(side_effect=lambda t, d, r : calls.append((d, r)))) :
			asyncio.run(task.cleanup_forum(thread))
		return calls[0]

	def test_abandoned_is_checked_first(self) :
		task = make_task([(CleanUpTypes.ABANDONED, None, None), (CleanUpTypes.OLD, 30, None)])
		thread = make_thread(owner=SimpleNamespace(id=99, name="gone"), history=[message(40)])
		delete, reason = self.run_cleanup(task, thread)
		self.assertTrue(delete)
		self.assertIn("no longer in the server", reason)

	def test_only_enabled_types_run(self) :
		task = make_task([(CleanUpTypes.INACTIVITY, 7, None)])
		thread = make_thread(owner=SimpleNamespace(id=99, name="gone"), history=[message(10)],
		                     first_message_missing=True)
		delete, reason = self.run_cleanup(task, thread)
		self.assertTrue(delete)
		self.assertIn("inactivity", reason)

	def test_nothing_enabled_keeps_the_thread(self) :
		thread = make_thread(owner=None, history=[message(400)], first_message_missing=True)
		self.assertEqual(self.run_cleanup(make_task(), thread), (False, ""))


if __name__ == "__main__" :
	unittest.main()
