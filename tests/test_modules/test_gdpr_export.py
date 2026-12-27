"""Tests for /gdpr data and the registry behind it (classes/gdpr/Registry.py, Sources.py, Export.py, item 04-7).

TestEveryTableIsRegistered fails when a table with a member ID in it isn't registered: add it to
classes/gdpr/Sources.py. The rest checks that members get everything about themselves and nothing about others.
"""
import json
import unittest
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from sqlalchemy import BigInteger, Integer

from database.database import create_bot_database, drop_bot_database

create_bot_database()

from classes.gdpr import Registry, Removal  # noqa: E402
from classes.gdpr.Export import build_file, build_summary  # noqa: E402
from classes.gdpr.Registry import Record  # noqa: E402
from classes.gdpr.Sources import MEMBER_LISTS  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.standing import Levels  # noqa: E402
from database.database import AfkStatus, AntiNukeQuarantine, AntiNukeTrusted, AutomodInfractions, Base, \
	BoosterRoles, Boosts, ChannelSnapshots, CountingChannels, Feeds, ForumSolveCredits, ForumThreads, KeepAlive, \
	LockdownSnapshots, ModCaseEdits, ModCases, ModmailBlocks, PermissionChanges, PermissionTemplates, \
	RolePanels, RoleSyncPairs, SavedEmbeds, ScheduledActions, ServerNetworkMembers, ServerNetworks, Staff, \
	StaffModeApproverGrants, StaffModePendingDeletes, StaffModeSessions, StandingObjections, StarboardEntries, SuggestionVotes, \
	Suggestions, Tags, TicketTranscripts, TicketTypes, Tickets, TranscriptDeletions, TranscriptServers  # noqa: E402
from database.transactions.GdprTransactions import GdprTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402
from database.transactions.StandingTransactions import StandingTransactions  # noqa: E402
from modules.Gdpr import Gdpr  # noqa: E402
from resources.configs.ConfigMapping import ConfigMapping, channel_lists, log_ignore_lists  # noqa: E402

HERE, LEFT = 1701, 1702
# OTHER contains ME, so a sloppy text search finds the wrong member.
ME, OTHER = 555000111222333444, 5550001112223334440
NOW = datetime.now(timezone.utc)

# Columns that look like they hold a member's ID, but never do.
NOT_A_MEMBER = {
	"server_id" : "a server", "guild" : "a server",
	"forum_id" : "a channel", "thread_id" : "a thread", "alert_channel" : "a channel",
	"role_id" : "a role", "alert_role" : "a role",
	"solved_tag_id" : "a forum tag", "stale_tag_id" : "a forum tag",
	"companion_message_id" : "the bot's own message",
	"last_message_id" : "a message",
	"snapshot_id" : "a row in channel_snapshots",
	"panel_id" : "a role panel",
	"embed_id" : "a saved embed",
	"rule_id" : "an automod rule", "case_id" : "a row in mod_cases",
	"member_count" : "a number of members",
	"transcript_id" : "a row in ticket_transcripts",
	"channel_id" : "a channel", "message_id" : "the bot's own message",
	"staff_role_id" : "a role", "parent_id" : "a channel",
	"old_channel_id" : "a channel", "new_channel_id" : "a channel",
	"type_id" : "a ticket type", "ticket_id" : "a row in tickets", "controls_id" : "the bot's own message",
	"network_id" : "a server network", "home_server_id" : "a server", "target_server_id" : "a server",
	"home_role_id" : "a role", "target_role_id" : "a role",
	"extends_id" : "a row in staff_mode_sessions",
}
# Tables that hold a member's ID but aren't registered, with the reason. Prefer registering without an erase function.
NOT_REGISTERED: dict[str, str] = {}

MEMBER_WORDS = ("uid", "user", "member", "owner", "author", "helper", "moderator", "staff", "actor", "target", "guild")


def looks_like_an_id(column) -> bool :
	"""A whole number whose name ends in _id or _by, or says it's a person."""
	name = column.name.lower()
	return isinstance(column.type, (BigInteger, Integer)) and not (column.primary_key and name == "id") and (
			name.endswith(("_id", "_by")) or any(word in name for word in MEMBER_WORDS))


def add(*rows) -> None :
	with GdprTransactions().createsession() as session, session.begin() :
		session.add_all(rows)


def fill(member: int, other: int, offset: int = 0) -> None :
	"""One of everything about `member`, in HERE; `other` is the other person involved."""
	thread = 17010 + offset
	snapshot = json.dumps({"channels" : [{"id" : 1, "name" : "a", "overrides" : [
		{"id" : str(member), "type" : 1, "allow" : "1", "deny" : "0"}]}]})
	add(ForumThreads(thread_id=thread, server_id=HERE, forum_id=17, owner_id=member, solved_at=NOW, solved_by=other,
	                 closed_at=NOW),
	    ForumThreads(thread_id=thread + 1, server_id=HERE, forum_id=17, owner_id=other, solved_at=NOW, solved_by=member),
	    ForumSolveCredits(server_id=HERE, thread_id=thread, helper_id=member, credited_by=other),
	    KeepAlive(target_id=thread, server_id=HERE, added_by=member),
	    ScheduledActions(server_id=HERE, kind="end_role", target_id=member, run_at=NOW + timedelta(days=50)),
	    ScheduledActions(server_id=HERE, kind="end_lock", target_id=thread, run_at=NOW + timedelta(days=50),
	                     details=json.dumps({"by" : member, "role" : 9})),
	    PermissionChanges(server_id=HERE, run_by=member, kind="set", summary=f"Opened #a for <@{other}>"),
	    ChannelSnapshots(server_id=HERE, reason="daily", data=zlib.compress(snapshot.encode())),
	    AntiNukeTrusted(server_id=HERE, user_id=member, added_by=member),
	    AntiNukeQuarantine(server_id=HERE, member_id=member, roles="1,2", reason="kick"),
	    LockdownSnapshots(server_id=HERE, channel_id=thread, reason="panic", state="locked", overwrites=json.dumps(
		    [{"id" : str(member), "type" : 1, "allow" : "1", "deny" : "0"}])),
	    AfkStatus(server_id=HERE, user_id=member, message="lunch", missed="[[1, 2]]"),
	    Boosts(server_id=HERE, member_id=member, started_at=NOW - timedelta(days=9), ended_at=NOW, left_at=NOW),
	    Boosts(server_id=HERE, member_id=member, started_at=NOW),
	    BoosterRoles(server_id=HERE, member_id=member, role_id=17500 + offset),
	    PermissionTemplates(server_id=HERE, name=f"t{offset}", overwrites="[]", created_by=member),
	    RolePanels(server_id=HERE, channel_id=1, title="Pick", style="buttons", mode="normal", created_by=member),
	    SavedEmbeds(server_id=HERE, name=f"e{offset}", embed="{}", created_by=member),
	    Tags(server_id=HERE, name=f"t{offset}", text="Hi", created_by=member),
	    Feeds(server_id=HERE, channel_id=1, source="rss", name="News", address="https://example.com", created_by=member),
	    AutomodInfractions(server_id=HERE, member_id=member, rule_type="forum_length", action="delete", channel_id=17),
	    CountingChannels(channel_id=thread, server_id=HERE, mode="reset", last_counter_id=member),
	    Staff(uid=member, role="dev"))
	home = 17600 + offset
	ServerTransactions().add(home, "", "Home", 5, "", True)
	network = ServerNetworks(name="Shops", owner_id=member, home_server_id=home)
	add(network)
	add(ServerNetworkMembers(network_id=network.id, server_id=home, added_by=member))
	add(RoleSyncPairs(network_id=network.id, home_role_id=home + 1, target_server_id=home, target_role_id=2,
	                  created_by=member))
	add(ModmailBlocks(server_id=HERE, user_id=member, reason="Spam", blocked_by=other))
	add(StaffModeSessions(server_id=HERE, member_id=member, reason="Tidy up", minutes=60, status="ended", requested_at=NOW,
	                      approved_by=other, started_at=NOW, ends_at=NOW, ended_at=NOW, ended_by=other,
	                      actions=json.dumps({"counts" : {"channel_delete" : 1}})),
	    StaffModeSessions(server_id=HERE, member_id=member, reason="Again", minutes=60, status="active", requested_at=NOW),
	    StaffModeApproverGrants(server_id=HERE, member_id=member, role_id=9, got_at=NOW),
	    StaffModePendingDeletes(server_id=HERE, channel_id=thread, hidden_by=member, hidden_at=NOW, delete_at=NOW, state="waiting",
	                            overrides=json.dumps([{"id" : str(member), "type" : 1, "allow" : "1", "deny" : "0"}])))
	kind = TicketTypes(server_id=HERE, name=f"Help {offset}", staff_role_id=1, mode="thread", parent_id=1)
	add(kind)
	add(Tickets(server_id=HERE, number=offset + 1, type_id=kind.id, opener_id=member, thread_id=thread, source="panel",
	            claimed_by=other, closed_at=NOW, closed_by=other, close_reason="Solved"),
	    Tickets(server_id=HERE, number=offset + 2, type_id=kind.id, opener_id=member, thread_id=thread + 1, source="panel"),
	    Tickets(server_id=HERE, number=offset + 3, type_id=kind.id, opener_id=other, thread_id=thread + 2, source="panel",
	            claimed_by=member, closed_at=NOW, closed_by=member))
	add(TicketTranscripts(server_id=HERE, ticket_number=offset + 1, source="panel", type_name=kind.name, type_id=kind.id,
	                      opener_id=member, html=b"x", key_id="0" * 16, size=1, created_at=NOW, days=730, expires_at=NOW + timedelta(days=730)))
	add(TranscriptDeletions(server_id=HERE, ticket_number=offset + 3, images_only=False, deleted_by=member))
	add(TranscriptServers(server_id=home, terms_version=1, accepted_by=member, accepted_at=NOW))
	add(Suggestions(thread_id=thread, server_id=HERE, forum_id=17, author_id=member, status="denied", decided_by=other,
	                reason="No", decided_at=NOW))
	add(StarboardEntries(message_id=thread, server_id=HERE, channel_id=17, author_id=member, starboard_channel_id=18,
	                     starboard_message_id=19, stars=3))
	add(SuggestionVotes(thread_id=thread, user_id=member, up=True))
	add(StandingObjections(user_id=member))
	case = ModCases(server_id=HERE, number=offset + 1, type="warn", source="staff", member_id=member, moderator_id=other,
	                reason="spam")
	note = ModCases(server_id=HERE, number=offset + 2, type="note", source="staff", member_id=member, moderator_id=other,
	                reason="between staff")
	add(case, note)
	add(ModCaseEdits(case_id=case.id, editor_id=other, old_reason="old"))


class GdprCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		ServerTransactions().add(HERE, "owner_name", "Bookclub", 5, "", True, owner_id=ME)
		ServerTransactions().add(LEFT, "owner_name", "Old place", 5, "", False, owner_id=ME)
		fill(ME, OTHER)
		ConfigData().add_key(HERE, ConfigMapping.LOG_IGNORED_USERS, f"{ME},{OTHER}")

	def tearDown(self) :
		ConfigData().data.pop(str(HERE), None)
		drop_bot_database()

	def records(self, user_id: int) -> dict[str, list[Record]] :
		sections = Registry.collect(user_id)
		self.assertFalse([section.source.title for section in sections if section.failed])
		return {section.source.title : section.records for section in sections}


class TestEveryTableIsRegistered(unittest.TestCase) :

	def test_every_table_with_a_member_id(self) :
		registered = {table for source in Registry.sources() for table in source.tables}
		for table in Base.metadata.sorted_tables :
			columns = [c.name for c in table.columns if looks_like_an_id(c) and c.name not in NOT_A_MEMBER]
			with self.subTest(table=table.name) :
				self.assertTrue(
					not columns or table.name in registered or table.name in NOT_REGISTERED,
					f"{table.name} seems to hold member IDs in {columns}. Register it in classes/gdpr/Sources.py, or, if "
					f"a column holds something else, add it to NOT_A_MEMBER here with what it is.")

	def test_the_check_would_catch_a_new_table(self) :
		for name in ("member_id", "moderator_id", "run_by", "user", "target_id") :
			column = SimpleNamespace(name=name, type=BigInteger(), primary_key=False)
			self.assertTrue(looks_like_an_id(column) and name not in NOT_A_MEMBER, name)

	def test_registered_tables_exist_and_say_what_happens(self) :
		for source in Registry.sources() :
			self.assertTrue(source.on_removal.endswith("."), source.title)
			self.assertLessEqual(set(source.tables), set(Base.metadata.tables), source.title)

	def test_every_id_list_setting_is_known(self) :
		others = {ConfigMapping.IGNORED_CHANNELS, ConfigMapping.LOG_IGNORED_CHANNELS, ConfigMapping.LOG_IGNORED_ROLES,
		          ConfigMapping.LOG_IGNORED_BOTS}
		others |= {ConfigMapping.STAFFMODE_REQUESTERS, ConfigMapping.STAFFMODE_PROTECTED}
		staff_mode = [ConfigMapping.STAFFMODE_REQUESTERS, ConfigMapping.STAFFMODE_PROTECTED, ConfigMapping.STAFFMODE_APPROVERS]
		self.assertEqual(set(channel_lists + log_ignore_lists + staff_mode), others | set(MEMBER_LISTS),
		                 "does the new list hold member IDs? Then add it to MEMBER_LISTS in classes/gdpr/Sources.py")


class TestExport(GdprCase) :

	def test_everything_about_the_member(self) :
		found = self.records(ME)
		self.assertEqual({title for title, records in found.items() if records}, set(found) - {"Your removal requests"})
		self.assertEqual([len(found[title]) for title in ("Forum posts", "Timed actions", "Servers you own")], [2, 2, 2])
		self.assertEqual([record.kept for record in found["Servers you own"]], [True, False])
		self.assertEqual([record.kept for record in found["Server boosts"]], [False, True])

	def test_tickets(self) :
		closed, still_open, handled, ended = self.records(ME)["Tickets"]
		self.assertIn("reason: Solved", closed.text)
		self.assertEqual([record.kept for record in (closed, still_open, handled, ended)], [False, True, False, False])
		self.assertEqual((handled.text, ended.text.split(",")[1]), ("Ticket 3, Help 0: you handled it", " Help 0: you closed it"))

	def test_staff_mode(self) :
		ended, active = self.records(ME)["Staff mode"]
		self.assertIn("Tidy up. ended", ended.text)
		self.assertIn("channel delete: 1", ended.text)
		self.assertEqual([record.kept for record in (ended, active, *self.records(OTHER)["Staff mode"])], [True] * 4)
		self.assertEqual([record.text.split(": ")[1].split(",")[0] for record in self.records(OTHER)["Staff mode"]],
		                 ["you approved it", "you denied or ended it"])

	def test_modmail_blocks(self) :
		blocked, placed = self.records(ME)["Modmail blocks"][0], self.records(OTHER)["Modmail blocks"][0]
		self.assertTrue(blocked.kept)
		self.assertIn("Reason: Spam", blocked.text)
		self.assertNotIn("Spam", placed.text)

	def test_cases(self) :
		about, note = self.records(ME)["Moderation cases"]
		self.assertIn("about you: spam", about.text)
		self.assertNotIn("between staff", note.text)
		self.assertEqual([record.text.split(": ")[-1].split(",")[0] for record in self.records(OTHER)["Moderation cases"]],
		                 ["you opened it", "you opened it", "you changed its reason"])

	def test_only_their_own_data(self) :
		"""OTHER is in the same rows, and their ID contains ME's."""
		mine = build_file(ME, Registry.collect(ME))
		self.assertNotIn(str(OTHER), mine.replace(f"for <@{OTHER}>", ""), "only the summary ME wrote names OTHER")
		found = {title : records for title, records in self.records(OTHER).items() if records}
		self.assertEqual(set(found), {"Forum posts", "Solve credits", "Permission changes", "Moderation cases",
		                              "Server settings that name you", "Suggestions", "Tickets",
		                              "Modmail blocks", "Staff mode"})
		self.assertEqual(found["Permission changes"][0].text.split(", ", 1)[1], "run by staff: a change that names you")
		self.assertFalse(any(self.records(777).values()))
		self.assertFalse(any(self.records(int(str(ME)[:-1])).values()), "part of an ID is not the ID")

	def test_what_a_removal_leaves_is_marked_with_its_period(self) :
		"""What belongs to audit logs, warnings and community enforcement."""
		mine, others = self.records(ME), self.records(OTHER)
		text = {source.title : source.on_removal for source in Registry.sources()}
		for title, period in (("Permission changes", "7 days"), ("Roles taken by anti-nuke", "90 days"), ("Staff mode", "a year"),
		                      ("Channels waiting to be deleted", "until the channel is really gone")) :
			with self.subTest(title=title) :
				self.assertTrue(mine[title])
				self.assertTrue(all(record.kept for record in mine[title] + others[title]))
				self.assertIn("stay", text[title])
				self.assertIn(period, text[title])
		self.assertIn("3 years", text["Moderation cases"])
		self.assertIn("3 years", text["Automod rules you broke"])
		self.assertIn("2 years", text["Your removal requests"])

	def test_the_file_names_servers_and_says_what_a_removal_does(self) :
		text = build_file(ME, Registry.collect(ME))
		self.assertIn(f"[server: Bookclub ({HERE})]", text)
		for source in Registry.sources() :
			self.assertIn(f"== {source.title} ==", text)
		self.assertIn("If you ask for removal: Your credits for helping are deleted.", text)

	def test_what_cannot_be_read_is_not_left_out(self) :
		def broken(user_id) :
			raise RuntimeError("no database")

		with patch.dict(Registry._sources), self.assertLogs(level="ERROR") :
			Registry.register("Broken", broken, None, tables=(), on_removal="Stays.")
			sections = Registry.collect(ME)
		self.assertIn("could not be read", build_file(ME, sections))
		self.assertIn("Broken: could not be read", build_summary(ME, sections))
		self.assertLess(len(build_summary(ME, sections)), 2000)


class TestCommand(GdprCase) :

	def interaction(self, user_id=ME) :
		user = SimpleNamespace(id=user_id, send=AsyncMock())
		return SimpleNamespace(user=user, guild=None, response=SimpleNamespace(defer=AsyncMock()),
		                       followup=SimpleNamespace(send=AsyncMock()))

	async def data(self, interaction) :
		await Gdpr.data.callback(Gdpr(bot=None), interaction)

	async def test_it_goes_to_the_member_by_direct_message(self) :
		interaction = self.interaction()
		await self.data(interaction)
		summary = interaction.user.send.call_args.args[0]
		self.assertIn("Forum posts: 2", summary)
		self.assertIn("/gdpr removal", summary)
		text = interaction.user.send.call_args.kwargs["file"].fp.read().decode()
		self.assertIn(f"Discord user ID: {ME}", text)
		interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
		self.assertNotIn("Forum posts", interaction.followup.send.call_args.args[0])

	async def test_closed_direct_messages(self) :
		interaction = self.interaction()
		interaction.user.send.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason=""), "closed")
		await self.data(interaction)
		sent = interaction.followup.send.call_args
		self.assertTrue(sent.kwargs["ephemeral"])
		self.assertIn(f"Discord user ID: {ME}", sent.kwargs["file"].fp.read().decode())

	async def test_nothing_stored(self) :
		interaction = self.interaction(777)
		await self.data(interaction)
		self.assertIn("stores nothing about you", interaction.user.send.call_args.args[0])

	async def test_a_pending_removal_is_mentioned(self) :
		GdprTransactions().add(ME, NOW + timedelta(days=30))
		interaction = self.interaction()
		await self.data(interaction)
		self.assertIn(Removal.pending(ME), interaction.user.send.call_args.args[0])

	async def test_one_copy_at_a_time(self) :
		cog, interaction = Gdpr(bot=None), self.interaction()
		cog._busy.add(ME)
		await Gdpr.data.callback(cog, interaction)
		interaction.user.send.assert_not_called()
		self.assertIn("already", interaction.followup.send.call_args.args[0])

	def test_no_command_takes_a_member(self) :
		for command in Gdpr.__cog_app_commands__ :
			self.assertEqual(command.parameters, [], command.name)


class TestStanding(GdprCase) :
	"""Member standing (item 15-6): worked out for the copy, and stored nowhere."""

	def setUp(self) :
		super().setUp()
		StandingTransactions().switch_on(ME)  # fill() has them object; test_standing_objections.py covers that
		# ME is in HERE, left LEFT after a warning, and has nothing to do with the third server.
		add(ModCases(server_id=LEFT, number=900, type="warn", source="staff", member_id=ME, moderator_id=OTHER))
		joined = SimpleNamespace(joined_at=NOW - timedelta(days=400, hours=1))
		gone = AsyncMock(side_effect=discord.NotFound(SimpleNamespace(status=404, reason=""), "gone"))
		self.guilds = [SimpleNamespace(id=guild_id, get_member=lambda _, member=member : member, fetch_member=gone)
		               for guild_id, member in ((HERE, joined), (LEFT, None), (1799, None))]
		on = {Modules.get(Modules.MODERATION).key : "ENABLED"}
		self.config = {str(guild.id) : dict(on) for guild in self.guilds}
		patcher = patch.dict(ConfigData().data, self.config)
		patcher.start()
		self.addCleanup(patcher.stop)

	async def copy(self, user_id=ME) -> tuple[str, str] :
		"""The message and the file."""
		user = SimpleNamespace(id=user_id, send=AsyncMock())
		interaction = SimpleNamespace(user=user, response=SimpleNamespace(defer=AsyncMock()),
		                              followup=SimpleNamespace(send=AsyncMock()))
		await Gdpr.data.callback(Gdpr(bot=SimpleNamespace(guilds=self.guilds)), interaction)
		return user.send.call_args.args[0], user.send.call_args.kwargs["file"].fp.read().decode()

	async def test_the_breakdown_of_each_server(self) :
		with patch("classes.gdpr.Pending.is_pending", return_value=False), \
				patch.object(Levels, "bans_of", side_effect=lambda guild_id, _ : 3 if guild_id == HERE else None) as bans :
			summary, text = await self.copy()
			standings = [Levels.work_out(HERE, ME, self.guilds[0].get_member(ME), True, 3), Levels.work_out(LEFT, ME, None, False, None)]
		self.assertEqual([call.args for call in bans.call_args_list], [(HERE, ME), (LEFT, ME)])
		section = text.split("== Member standing ==\n")[1].split("\n\n")[0]
		here, left, removal = section.splitlines()
		for line, standing, guild_id in ((here, standings[0], HERE), (left, standings[1], LEFT)) :
			self.assertIn(standing.title, line)
			self.assertIn(f"({guild_id})]", line)
			for name, value in standing.breakdown() :
				self.assertIn(f"{name}: {value}", line)
		self.assertIn("Time in this server: 400 days", here)
		self.assertIn("Bans known to Banwatch: 3", here)
		self.assertIn("not in this server", left)
		self.assertIn("isn't stored", removal)
		self.assertIn("Member standing: 2 (see the file)", summary)
		self.assertNotIn("1799", text)

	async def test_not_where_the_module_is_off(self) :
		ConfigData().data[str(LEFT)] = {}
		with patch("classes.gdpr.Pending.is_pending", return_value=False) :
			summary, _ = await self.copy()
		self.assertIn("Member standing: 1", summary)

	async def test_someone_with_nothing_stored(self) :
		self.guilds = self.guilds[:1]
		with patch("classes.gdpr.Pending.is_pending", return_value=False) :
			summary, _ = await self.copy(777)
		self.assertIn("stores nothing about you", summary)
		self.assertIn("Member standing: 1", summary)
		self.assertNotIn("/gdpr removal", summary)

	async def test_what_cannot_be_worked_out_is_not_left_out(self) :
		with patch("classes.gdpr.Pending.is_pending", return_value=False), patch.object(Levels, "work_out", side_effect=RuntimeError), \
				self.assertLogs(level="ERROR") :
			summary, text = await self.copy()
		self.assertIn("Member standing: could not be read", summary)
		self.assertIn("could not be read just now", text.split("== Member standing ==")[1])

	async def test_not_mentioned_before_the_review_is_approved(self) :
		with patch("classes.gdpr.Pending.is_pending", return_value=True), patch.object(Levels, "work_out") as work, \
				patch.object(Levels, "bans_of") as bans :
			summary, text = await self.copy()
		work.assert_not_called()
		bans.assert_not_called()
		self.assertNotIn("Member standing", summary)
		self.assertNotIn("== Member standing ==", text)

	def test_a_removal_has_nothing_to_do_there(self) :
		self.assertNotIn("Member standing", [source.title for source in Registry.sources()])


if __name__ == "__main__" :
	unittest.main()
