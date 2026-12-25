"""Tests for /gdpr removal (classes/gdpr/Removal.py, views/buttons/GdprRemoval.py, overhaul item 04-7).

After 30 days everything that can be erased is gone, unless the member cancels. Nobody else's data is touched, and a
removal that fails is tried again.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from classes.gdpr import Registry, Removal
from classes.gdpr.Registry import Record
from classes.kernel import Scheduler
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory
from classes.support import RetentionPolicy
from database.database import AntiNukeQuarantine, AutomodInfractions, ForumSolveCredits, ForumThreads, GdprRemovals, \
	KeepAlive, ModCases, ModmailBlocks, PermissionChanges, ScheduledActions, Servers, StaffModePendingDeletes, \
	StaffModeSessions
from database.exceptions.CommitError import CommitError
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.GdprTransactions import GdprTransactions
from database.transactions.ServerTransactions import ServerTransactions
from modules.Gdpr import Gdpr
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_gdpr_export as base
from tests.test_modules.test_gdpr_export import HERE, LEFT, ME, NOW, OTHER
from views.buttons.GdprRemoval import CancelRemoval, RequestRemoval

# With room for a slow run: NOW is the moment this file was loaded.
DAY_30 = NOW + timedelta(days=30, hours=12)


def rows(query) -> list :
	return GdprTransactions().rows(query)


class RemovalCase(base.GdprCase) :

	def setUp(self) :
		super().setUp()
		base.fill(OTHER, ME, offset=100)
		self.guild = SimpleNamespace(id=HERE, get_member=lambda i : object())
		self.bot = SimpleNamespace(get_guild=lambda i : self.guild if i == HERE else None)
		self.user = MagicMock(id=ME, mention=f"<@{ME}>")
		self.user.__str__.return_value = "sam"
		router = patch.object(Removal, "LogRouter")
		self.post = router.start().post
		self.addCleanup(router.stop)

	def tearDown(self) :
		Queue().clear()
		super().tearDown()

	def erasable(self, user_id: int) -> dict[str, int] :
		return {s.source.title : len(s.erasable) for s in Registry.collect(user_id) if s.erasable}


class TestErasing(RemovalCase) :

	async def test_everything_is_gone_after_30_days(self) :
		others = self.records(OTHER)
		await Removal.request(self.bot, self.user)
		self.assertEqual(await Removal.purge_due(), 0, "not before")
		self.assertIn("Forum posts", self.erasable(ME))
		self.assertEqual(await Removal.purge_due(DAY_30), 1)
		# The member's timed action is due now; its row goes when it has run.
		self.assertEqual(self.erasable(ME), {"Timed actions" : 1})
		self.assertIsNone(Removal.pending(ME))
		self.assertEqual(await Removal.purge_due(DAY_30), 0, "only once")
		left = self.records(OTHER)
		for title in ("Forum posts", "Threads you had kept open", "Timed actions", "Server settings that name you",
		              "Permission changes") :
			self.assertEqual(len(left[title]), len(others[title]), title)

	async def test_what_is_left_works_without_the_member(self) :
		self.assertEqual(Registry.erase(ME), [])
		post = ForumThreadTransactions().get(17010)
		self.assertEqual((post.owner_id, post.solved_by), (0, OTHER))
		self.assertIsNotNone(post.closed_at, "so the bot doesn't open it again")
		self.assertIsNone(ForumThreadTransactions().get(17011).solved_by)
		self.assertEqual(rows(select(KeepAlive.added_by).order_by(KeepAlive.target_id)), [0, OTHER])
		self.assertEqual(rows(select(ForumSolveCredits.helper_id)), [OTHER])
		self.assertEqual(rows(select(ForumSolveCredits.credited_by)), [0])
		self.assertEqual(ConfigData().get_id_list(HERE, ConfigMapping.LOG_IGNORED_USERS), {OTHER})

	async def test_what_belongs_to_enforcement_stays(self) :
		"""The rule: audit logs, warnings and community enforcement can't be wiped with /gdpr removal."""
		kept = (ModCases, AutomodInfractions, StaffModeSessions, StaffModePendingDeletes, AntiNukeQuarantine, PermissionChanges)

		def everything() -> list[list[tuple]] :
			with GdprTransactions().createsession() as session :
				return [[tuple(row) for row in session.execute(select(model.__table__).order_by(model.id))] for model in kept]

		before = everything()
		self.assertTrue(all(before))
		await Removal.request(self.bot, self.user)
		self.assertEqual(await Removal.purge_due(DAY_30), 1)
		self.assertEqual(everything(), before)
		self.assertIn((ME, OTHER), [(row.member_id, row.approved_by) for row in rows(select(StaffModeSessions))])
		self.assertEqual(set(rows(select(PermissionChanges.run_by))), {ME, OTHER})
		self.assertIn(f"Opened #a for <@{ME}>", rows(select(PermissionChanges.summary)))

	async def test_the_block_stays_but_not_who_placed_it(self) :
		Registry.erase(OTHER)
		self.assertEqual({(row.user_id, row.blocked_by) for row in rows(select(ModmailBlocks))}, {(ME, None), (OTHER, ME)})

	async def test_the_last_member_of_a_list_removes_the_setting(self) :
		ConfigData().add_key(HERE, ConfigMapping.LOG_IGNORED_USERS, ME, overwrite=True)
		Registry.erase(ME)
		self.assertNotIn(ConfigMapping.LOG_IGNORED_USERS, ConfigData().get_guild(HERE))

	async def test_something_temporary_ends_instead_of_becoming_permanent(self) :
		ran = []

		async def end_role(action) :
			ran.append(action.target_id)

		with patch.dict(Scheduler._handlers, {"end_role" : end_role, "end_lock" : end_role}) :
			Registry.erase(ME)
			Scheduler.run_due(datetime.now(timezone.utc) + timedelta(seconds=5))
			while not Queue().empty() :
				await Queue().start()
		self.assertEqual(ran, [ME])
		self.assertNotIn("Timed actions", self.erasable(ME))
		details = [json.loads(d) for d in rows(select(ScheduledActions.details).where(ScheduledActions.kind == "end_lock"))]
		self.assertCountEqual(details, [{"by" : 0, "role" : 9}, {"by" : OTHER, "role" : 9}])

	async def test_an_owner_is_only_forgotten_where_the_bot_has_left(self) :
		Registry.erase(ME)
		self.assertEqual((ServerTransactions().get(HERE).owner_id, ServerTransactions().get(HERE).owner), (ME, "owner_name"))
		self.assertEqual((ServerTransactions().get(LEFT).owner_id, ServerTransactions().get(LEFT).owner), (None, ""))

	async def test_a_boost_that_is_still_going_stays(self) :
		Registry.erase(ME)
		self.assertEqual([record.kept for record in self.records(ME)["Server boosts"]], [True])
		self.assertEqual(len(self.records(OTHER)["Server boosts"]), 2)

	async def test_a_failure_is_tried_again_and_does_not_stop_the_rest(self) :
		def broken(user_id) :
			raise SQLAlchemyError("locked")

		await Removal.request(self.bot, self.user)
		with patch.dict(Registry._sources) :
			credits = Registry._sources["Solve credits"]
			Registry.register("Solve credits", credits.export, broken, tables=credits.tables, on_removal="x.")
			with self.assertLogs(level="ERROR") as logs :
				self.assertEqual(await Removal.purge_due(DAY_30), 0)
		self.assertIn("Failed: Solve credits", logs.output[-1])
		self.assertNotIn("Forum posts", self.erasable(ME))
		self.assertIsNotNone(Removal.pending(ME))
		self.assertEqual(await Removal.purge_due(DAY_30), 1)
		self.assertNotIn("Solve credits", self.erasable(ME))

	async def test_a_failed_write_raises(self) :
		"""commit() only logs a failure, and then a member would be told that their data is gone."""
		with self.assertRaises(SQLAlchemyError) :
			GdprTransactions().apply(Servers.__table__.update().where(Servers.id == HERE).values(name=None))

	async def test_what_isnt_decided_is_left_alone(self) :
		with patch.dict(Registry._sources) :
			Registry.register("Cases", lambda user_id : [Record("A warning", HERE)], None, tables=(), on_removal="Stays.")
			self.assertEqual(Registry.erase(ME), [])
			self.assertEqual(len(Registry.collect(ME)[-1].records), 1)

	async def test_the_daily_task_runs_it(self) :
		from tasks.ServerTasks import ServerTasks
		task = ServerTasks.__new__(ServerTasks)
		with patch("tasks.ServerTasks.RetentionPolicy") as retention, \
				patch.object(Removal, "purge_due", AsyncMock(side_effect=RuntimeError)) as purge, \
				self.assertLogs(level="ERROR") :
			retention.run_all.side_effect = RuntimeError  # one failing doesn't stop the other, or the task
			await ServerTasks.enforce_retention.coro(task)
		purge.assert_awaited_once()


class TestKeepingRequests(RemovalCase) :

	def test_two_years_after_they_ended(self) :
		purge = next(p for p in RetentionPolicy.registered() if p.name == "removal requests")
		now = datetime.now(timezone.utc)
		over, under = now - timedelta(days=730, minutes=5), now - timedelta(days=729)
		base.add(*(GdprRemovals(user_id=user_id, requested_at=now - timedelta(days=3000), purge_at=now - timedelta(days=2970),
		                        done_at=done, cancelled_at=cancelled)
		           for user_id, done, cancelled in ((1, over, None), (2, under, None), (3, None, over), (4, None, under), (5, None, None))))
		self.assertEqual(purge.run(purge.days), 2)
		self.assertEqual(rows(select(GdprRemovals.user_id).order_by(GdprRemovals.user_id)), [2, 4, 5], "an open one never goes")


class TestDeadline(unittest.TestCase) :

	def test_30_days_but_never_more_than_a_month(self) :
		for asked, due in (((2026, 1, 1), (2026, 1, 31)), ((2026, 1, 31), (2026, 2, 28)), ((2028, 1, 30), (2028, 2, 29)),
		                   ((2026, 2, 10), (2026, 3, 10)), ((2026, 2, 28), (2026, 3, 28)), ((2026, 4, 5), (2026, 5, 5)),
		                   ((2026, 12, 15), (2027, 1, 14))) :
			with self.subTest(asked=asked) :
				self.assertEqual(Removal.deadline(datetime(*asked, 9, tzinfo=timezone.utc)), datetime(*due, 9, tzinfo=timezone.utc))


class TestAskingAndCancelling(RemovalCase) :

	def interaction(self, user=None) :
		return SimpleNamespace(user=user or self.user, client=self.bot, guild=None, edit_original_response=AsyncMock(),
		                       response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
		                       followup=SimpleNamespace(send=AsyncMock()))

	async def command(self, user=None) :
		interaction = self.interaction(user)
		await Gdpr.removal.callback(Gdpr(bot=self.bot), interaction)
		interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
		sent = interaction.followup.send.call_args
		self.assertTrue(sent.kwargs["ephemeral"])
		return sent.args[0], sent.kwargs.get("view")

	async def test_from_question_to_cancelled(self) :
		text, view = await self.command()
		self.assertIsInstance(view, RequestRemoval)
		self.assertIn("**Forum posts** (4)", text)
		self.assertLess(text.index("Forum posts"), text.index("This stays"))
		self.assertLess(text.index("This stays"), text.index("The bot's own team"))
		self.assertLess(len(text), 2000)
		self.assertIsNone(Removal.pending(ME), "nothing happens before they confirm")

		press = self.interaction()
		await view.confirm.callback(press)
		when = Removal.pending(ME)
		self.assertIn(when, press.edit_original_response.call_args.kwargs["content"])
		planned = GdprTransactions().pending(ME).purge_at
		self.assertAlmostEqual(planned.timestamp(), Removal.deadline(datetime.now(timezone.utc)).timestamp(), delta=600)
		self.assertIn(f"after {Removal.days_left()} days", text)

		text, view = await self.command()
		self.assertIsInstance(view, CancelRemoval)
		self.assertIn(when, text)
		press = self.interaction()
		await view.cancel.callback(press)
		self.assertIn("cancelled", press.edit_original_response.call_args.kwargs["content"])
		self.assertEqual(await Removal.purge_due(DAY_30), 0)
		self.assertIn("Forum posts", self.erasable(ME))
		await view.cancel.callback(press)
		self.assertIn("no removal to cancel", press.edit_original_response.call_args.kwargs["content"])

	async def test_only_the_member_can_press(self) :
		for view in (RequestRemoval(ME), CancelRemoval(ME)) :
			stranger = self.interaction(MagicMock(id=OTHER))
			self.assertFalse(await view.interaction_check(stranger))
			self.assertTrue(stranger.response.send_message.call_args.kwargs["ephemeral"])
			self.assertTrue(await view.interaction_check(self.interaction()))

	async def test_keeping_the_data(self) :
		press = self.interaction()
		await RequestRemoval(ME).decline.callback(press)
		self.assertIn("Nothing was changed", press.response.edit_message.call_args.kwargs["content"])
		self.assertIsNone(Removal.pending(ME))

	async def test_nothing_to_delete(self) :
		text, view = await self.command(MagicMock(id=777))
		self.assertIsNone(view)
		self.assertIn("nothing about you that can be deleted", text)
		self.assertNotIn("This stays", text)

	async def test_what_stays_is_said_before_they_confirm(self) :
		text, _ = await self.command()
		goes, stays = text.split("**This stays:**")
		for title in ("Staff mode", "Permission changes", "Roles taken by anti-nuke", "Channels waiting to be deleted") :
			self.assertNotIn(f"**{title}**", goes)
			self.assertIn(f"**{title}**", stays)

	async def test_only_things_that_stay(self) :
		"""Nothing to confirm, and the message fits however much there is."""
		base.add(StaffModeSessions(server_id=HERE, member_id=778, reason="x", minutes=60, status="ended", requested_at=NOW))
		text, view = await self.command(MagicMock(id=778))
		self.assertIsNone(view)
		self.assertIn("nothing about you that can be deleted", text)
		self.assertIn("deleted a year after it was made", text)
		with patch.dict(Registry._sources) :
			for number in range(20) :
				Registry.register(f"Thing {number}", lambda user_id : [Record("x")], None, tables=(), on_removal="It stays, " * 12 + "really.")
			text, _ = await self.command(MagicMock(id=778))
		self.assertLess(len(text), 2000)
		self.assertIn("Thing 19", text)

	async def test_a_long_question_drops_the_details(self) :
		with patch.dict(Registry._sources) :
			for number in range(20) :
				Registry.register(f"Thing {number}", lambda user_id : [Record("x")], lambda user_id : 0, tables=(),
				                  on_removal="It goes away, " * 8 + "really.")
			text, _ = await self.command()
		self.assertLess(len(text), 2000)
		self.assertIn("Thing 19", text)

	async def test_asking_twice_keeps_the_first_date(self) :
		first = await Removal.request(self.bot, self.user)
		with patch.object(Removal, "GRACE_DAYS", 60) :
			self.assertEqual(await Removal.request(self.bot, self.user), first)
		self.assertEqual(len(rows(select(GdprRemovals))), 1)

	async def test_a_request_that_is_not_saved_is_not_confirmed(self) :
		with patch.object(GdprTransactions, "pending", return_value=None) :
			with self.assertRaises(CommitError) :
				await Removal.request(self.bot, self.user)
		self.post.assert_not_called()

	async def test_servers_are_told(self) :
		await Removal.request(self.bot, self.user)
		(guild, category, entry), _ = self.post.call_args
		self.assertEqual((guild, category, entry.member), (self.guild, LogCategory.MODERATION, None))
		for part in (f"<@{ME}>", "forum posts", "solve credits", Removal.pending(ME)) :
			self.assertIn(part, entry.text)
		self.assertNotIn("team", entry.text)
		await Removal.cancel(self.bot, self.user)
		self.assertIn("cancelled", self.post.call_args.args[2].text)
		self.assertEqual(self.post.call_count, 2)
		self.guild.get_member = lambda i : None
		await Removal.request(self.bot, self.user)
		self.assertEqual(self.post.call_count, 2, "a server they left isn't told")


if __name__ == "__main__" :
	unittest.main()
