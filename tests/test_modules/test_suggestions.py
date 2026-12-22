"""Tests for suggestions (classes/engagement/Suggestions.py, views/engagement/SuggestionVote.py, /suggestion, overhaul
item 08-2).

Clicks go through discord.py's own view store, filled only with what main.py registers at boot, as after a restart.
Posts and Discord's answers are faked. Runs against the test database, and the queue is drained by hand.
"""
import ast
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.components import _component_factory
from discord.ui.view import ViewStore

from classes.discordcontrollers.forum import Solved
from classes.engagement import Suggestions
from classes.engagement.Suggestions import SuggestionError
from classes.gdpr import Registry
from classes.kernel import Modules, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.support.PermissionNotice import PermissionNotice
from data.enums.Suggestions import SuggestionStatus
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from database.transactions.SuggestionTransactions import SuggestionTransactions, VotingClosed
from listeners.ForumThreads import ForumThreads
from modules.Suggestions import SuggestionCommands
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules import test_counting as base
from tests.test_modules.test_counting import (BOT_ROLE, FRIEND, GUILD, MEMBER, MODULE, NEEDED, OWNER, STAFF, STAFF_ROLE,
                                              http_error)
from tests.test_modules.test_role_panels import Click
from views.engagement.SuggestionVote import SuggestionVote

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FORUM, OTHER_FORUM, POST = 301, 302, 3010
PENDING, APPROVED, DENIED, IMPLEMENTED = SuggestionStatus
UI = 9  # another tag


class SuggestionCase(base.EngagementCase) :
	"""A suggestions forum with its four tags and one more, and a post."""

	def setUp(self) :
		super().setUp()
		self.rows = SuggestionTransactions()
		self.config[ConfigMapping.SUGGESTION_FORUM] = str(FORUM)
		self.forum = self.make_forum(FORUM, *(status.label for status in SuggestionStatus), "UI")
		self.thread = self.make_post(POST)
		self.listener = ForumThreads(self.bot)
		self.dms = []
		self.dm_error = None

		async def dm(member, text, *, allowed_mentions) :
			if self.dm_error :
				raise self.dm_error
			self.assertEqual(allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())
			self.dms.append((member.id, text))

		self.start(patch.object(discord.Member, "send", dm))

	def make_forum(self, forum_id, *tags) :
		forum = discord.ForumChannel(state=self.server.state, guild=self.guild, data={
			"id" : forum_id, "name" : "ideas", "type" : 15, "position" : 0, "permission_overwrites" : [],
			"available_tags" : [{"id" : place, "name" : name, "moderated" : False, "emoji_id" : None, "emoji_name" : None}
			                    for place, name in enumerate(tags, start=5)]})
		self.guild._add_channel(forum)
		return forum

	def tag(self, name) -> discord.ForumTag :
		return discord.utils.get(self.forum.available_tags, name=name)

	def make_post(self, thread_id, forum=None, tags=(), author=MEMBER) :
		forum = forum or self.forum
		thread = MagicMock(spec=discord.Thread, id=thread_id, parent_id=forum.id, guild=self.guild,
		                   owner_id=author, archived=False, applied_tags=[self.tag(name) for name in tags],
		                   mention=f"<#{thread_id}>", jump_url="https://post")
		thread.parent = forum
		thread.name = "More @everyone **pings**"
		thread.permissions_for = forum.permissions_for
		self.sent, self.edits, self.steps = [], [], []

		async def send(content, *, view=None, allowed_mentions) :
			self.assertEqual(allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())
			self.steps.append("sent")
			self.sent.append(SimpleNamespace(content=content, view=view, id=8000 + len(self.sent)))
			return self.sent[-1]

		async def edit(**changes) :
			changes.pop("reason")
			self.steps.append(changes)
			for name, value in changes.items() :
				setattr(thread, name, value)

		async def edit_message(**changes) :
			self.edits.append(changes)

		thread.send = AsyncMock(side_effect=send)
		thread.edit = AsyncMock(side_effect=edit)
		thread.get_partial_message.return_value.edit = AsyncMock(side_effect=edit_message)
		return thread

	async def post(self, thread=None, author=MEMBER, drain=True) :
		thread = thread or self.thread
		await self.listener.on_message(self.message("Add this", author, thread, id=thread.id))
		if drain :
			await self.drain()
		return thread

	def tags(self, thread=None) :
		return [tag.name for tag in (thread or self.thread).applied_tags]

	async def vote(self, vote, user=MEMBER, thread_id=POST) :
		custom_id = f"fm:suggest:{vote}:{thread_id}"
		_, view = Suggestions.SuggestionVote.render(SimpleNamespace(status="pending", thread_id=thread_id), 0, 0)
		components = [_component_factory(row) for row in view.to_components()]
		message = SimpleNamespace(id=8000, components=components, interaction_metadata=None, flags=discord.MessageFlags())
		click = Click(self.guild, self.user(user), data={"custom_id" : custom_id, "component_type" : 2}, message=message,
		              extras={})
		store = ViewStore(self.server.state)  # empty, as after a restart
		store.add_dynamic_items(SuggestionVote)
		store.dispatch_view(2, custom_id, click)
		for task in list(store._ViewStore__tasks) :
			await task
		return click

	@staticmethod
	def counts(view) -> list[str] :
		return [item.item.label for item in view.children]


class TestNewPosts(SuggestionCase) :

	async def test_voting_and_the_pending_tag(self) :
		self.thread.applied_tags = [self.tag("UI")]
		await self.post()
		message, = self.sent
		self.assertIn("**Pending**", message.content)
		self.assertEqual([item.custom_id for item in message.view.children], [f"fm:suggest:up:{POST}", f"fm:suggest:down:{POST}"])
		self.assertEqual(self.counts(message.view), ["0", "0"])
		self.assertEqual(self.tags(), ["UI", "Pending"])
		row = self.rows.get(POST)
		self.assertEqual((row.author_id, row.status, row.vote_message_id, row.forum_id), (MEMBER, PENDING, message.id, FORUM))

	async def test_only_once(self) :
		await self.post()
		await self.post()
		self.assertEqual(len(self.sent), 1)

	async def test_other_posts_are_left_alone(self) :
		other = self.make_forum(OTHER_FORUM)
		await self.post(self.make_post(3020, other))
		await self.post(author=SimpleNamespace(id=8, bot=True))
		await self.listener.on_message(self.message("a reply", MEMBER, self.thread))
		self.config[ConfigMapping.IGNORED_CHANNELS] = str(FORUM)
		await self.post()
		del self.config[ConfigMapping.IGNORED_CHANNELS]
		self.config[MODULE] = "DISABLED"
		await self.post()
		self.config[MODULE] = "ENABLED"
		del self.config[ConfigMapping.SUGGESTION_FORUM]
		await self.post()
		self.assertEqual((self.sent, self.rows.get(POST)), ([], None))

	async def test_a_full_or_untagged_forum_still_gets_voting(self) :
		full = [SimpleNamespace(id=n, name=f"t{n}") for n in range(50, 55)]
		self.thread.applied_tags = full
		await self.post()
		self.assertEqual((len(self.sent), self.thread.applied_tags), (1, full))
		plain = self.make_forum(OTHER_FORUM, "UI")
		self.config[ConfigMapping.SUGGESTION_FORUM] = str(OTHER_FORUM)
		thread = await self.post(self.make_post(3020, plain))
		thread.edit.assert_not_awaited()
		self.assertEqual(len(self.sent), 1)

	async def test_a_post_that_automod_removed(self) :
		self.thread.send.side_effect = http_error(404)
		await self.post()
		self.assertIsNone(self.rows.get(POST))

	async def test_missing_permissions(self) :
		self.thread.send.side_effect = http_error(403)
		await self.post()
		self.assertEqual(self.notice.await_args.kwargs["missing"], ["send_messages_in_threads"])

	async def test_a_deleted_post_takes_its_votes_along(self) :
		await self.post()
		await self.vote("up")
		await self.listener.on_raw_thread_delete(SimpleNamespace(thread_id=POST))
		self.assertEqual((self.rows.get(POST), self.rows.votes(POST)), (None, (0, 0)))
		await self.post(self.make_post(POST))
		await self.listener.on_guild_channel_delete(self.forum)
		self.assertIsNone(self.rows.get(POST))


class TestVoting(SuggestionCase) :

	async def test_one_vote_that_can_change(self) :
		await self.post()
		click = await self.vote("up")
		self.assertEqual(self.counts(click.acknowledged["view"]), ["1", "0"])
		self.assertIn("You voted ✅", click.answer)
		click = await self.vote("down")
		self.assertEqual(self.counts(click.acknowledged["view"]), ["0", "1"])
		await self.vote("up", FRIEND)
		self.assertEqual(self.rows.votes(POST), (1, 1))
		click = await self.vote("down")
		self.assertEqual((self.rows.votes(POST), click.answer), ((1, 0), "Your vote was taken back."))

	async def test_not_after_a_decision(self) :
		await self.post()
		await self.vote("up")
		await Suggestions.decide(self.thread, APPROVED, self.user(OWNER), "Good")
		self.assertIn("no longer vote", (await self.vote("down")).answer)
		self.assertEqual(self.rows.votes(POST), (1, 0))
		self.assertIn("no longer vote", (await self.vote("up", thread_id=4)).answer)
		with self.assertRaises(VotingClosed) :
			self.rows.vote(POST, FRIEND, True)

	async def test_the_module_is_off(self) :
		await self.post()
		self.config[MODULE] = "DISABLED"
		self.assertIn("module is off", (await self.vote("up")).answer)
		self.assertEqual(self.rows.votes(POST), (0, 0))

	async def test_a_vote_counts_when_the_message_cannot_be_updated(self) :
		await self.post()
		with patch.object(Click, "_edit", side_effect=http_error(500)), self.assertLogs(level="WARNING") :
			await self.vote("up")
		self.assertEqual(self.rows.votes(POST), (1, 0))

	def test_registered_at_boot(self) :
		with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as file :
			calls = {ast.unparse(node) for node in ast.walk(ast.parse(file.read())) if isinstance(node, ast.Call)}
		self.assertIn("bot.add_dynamic_items(SuggestionVote)", calls)


class TestDecisions(SuggestionCase) :

	async def decide(self, status, reason="Because", by=OWNER) :
		return await Suggestions.decide(self.thread, status, self.user(by), reason)

	async def test_each_decision(self) :
		self.thread.applied_tags = [self.tag("UI")]
		await self.post()
		await self.vote("up")
		for status in (APPROVED, IMPLEMENTED, DENIED) :
			self.assertEqual(await self.decide(status, "One\n@everyone"), [])
			self.assertEqual(self.tags(), ["UI", status.label])
			self.assertEqual(self.sent[-1].content, f"{status.emoji} **{status.label}** by <@{OWNER}>\n> One\n> @everyone")
			self.assertIn(f"**{status.label}**", self.edits[-1]["content"])
			self.assertEqual(self.counts(self.edits[-1]["view"]), ["1", "0"])
			self.assertTrue(all(item.item.disabled for item in self.edits[-1]["view"].children))
			to, text = self.dms[-1]
			self.assertEqual(to, MEMBER)
			for part in (status.label, "> One", "https://post", "**Test**") :
				self.assertIn(part, text)
			self.assertNotIn("@everyone **pings**", text)
		row = self.rows.get(POST)
		self.assertEqual((row.status, row.decided_by, row.reason), (DENIED, OWNER, "One\n@everyone"))

	async def test_the_same_decision_twice(self) :
		await self.post()
		await self.decide(DENIED)
		with self.assertRaises(SuggestionError) :
			await self.decide(DENIED, "Another reason")
		self.assertEqual((len(self.dms), self.rows.get(POST).reason), (1, "Because"))

	async def test_a_failed_dm_stays_private(self) :
		await self.post()
		posted = len(self.sent)
		for error, words in ((http_error(403), "can't send them a DM"), (http_error(500), "can't send them a DM")) :
			self.dm_error = error
			note, = await self.decide(APPROVED if error.status == 403 else DENIED)
			self.assertIn(words, note)
		self.assertEqual(len(self.sent), posted + 2, "only the decisions")
		self.notice.assert_not_awaited()

	async def test_an_author_who_left(self) :
		await self.post()
		self.guild._remove_member(self.user(MEMBER))
		self.guild._state.http.get_member = AsyncMock(side_effect=http_error(404))
		self.assertIn("no longer in this server", (await self.decide(APPROVED))[0])

	async def test_an_author_who_was_erased(self) :
		await self.post()
		await self.vote("up")
		await self.decide(DENIED, by=STAFF)
		self.assertEqual(Registry.erase(MEMBER) + Registry.erase(STAFF), [])
		row = self.rows.get(POST)
		self.assertEqual((row.author_id, row.reason, row.decided_by, self.rows.votes(POST)), (0, None, None, (0, 0)))
		self.assertIn("don't know who it is", (await self.decide(APPROVED))[0])
		self.assertEqual(len(self.dms), 1)

	async def test_a_closed_post_is_closed_again(self) :
		await self.post()
		ForumThreadTransactions().add(POST, GUILD, FORUM, MEMBER)
		self.thread.archived = True
		self.steps.clear()
		self.assertEqual(await self.decide(APPROVED), [])
		self.assertEqual(self.steps[0], {"archived" : False})
		self.assertEqual(self.steps[-1], {"archived" : True})
		self.assertIsNotNone(ForumThreadTransactions().get(POST).closed_at)

	async def test_a_post_from_before(self) :
		self.assertEqual(await self.decide(APPROVED), [])
		self.assertEqual((self.dms[0][0], self.tags()), (MEMBER, ["Approved"]))
		self.thread = self.make_post(3020, self.make_forum(OTHER_FORUM))
		with self.assertRaises(SuggestionError) :
			await self.decide(APPROVED)
		self.assertIsNone(self.rows.get(3020))

	async def test_what_did_not_work_is_told(self) :
		await self.post()
		self.thread.edit.side_effect = http_error(403)
		self.assertIn("Manage Threads", (await self.decide(APPROVED))[0])
		self.thread.send.side_effect = http_error(403)
		notes = await self.decide(DENIED)
		self.assertIn("couldn't post it in the suggestion", notes[0])
		self.assertEqual(len(self.dms), 2, "the author hears about it either way")

	async def test_a_missing_tag(self) :
		self.forum = self.make_forum(OTHER_FORUM, "Pending")
		self.config[ConfigMapping.SUGGESTION_FORUM] = str(OTHER_FORUM)
		self.thread = await self.post(self.make_post(3020))
		self.assertEqual(self.tags(), ["Pending"])
		self.assertIn("no **Denied** tag", (await self.decide(DENIED))[0])
		self.assertEqual(self.tags(), [])


class TestBesideTheForumsModule(SuggestionCase) :

	async def test_replies_still_reach_the_nudge_ladder(self) :
		self.config[Modules.get(Modules.FORUMS).key] = "ENABLED"
		ForumThreadTransactions().add(POST, GUILD, FORUM, MEMBER)
		with patch("listeners.ForumThreads.Nudge.reset", AsyncMock()) as reset, patch("listeners.ForumThreads.Sla.on_reply") :
			await self.post(drain=False)
			reset.assert_not_awaited()
			await self.listener.on_message(self.message("reply", FRIEND, self.thread))
		reset.assert_awaited_once()

	def test_the_tag_limit_is_discords(self) :
		self.assertEqual(Suggestions.MAX_TAGS, Solved.MAX_TAGS)


class TestCommands(SuggestionCase) :

	async def run_command(self, command, *args, user=OWNER, channel=None, confirm=None, **options) -> str :
		click = self.click(user)
		if channel is not None :
			click.channel = channel
		answers = []

		async def followup(text, *, ephemeral, allowed_mentions=None, view=None) :
			self.assertTrue(ephemeral)
			answers.append(text)
			if view is not None :
				view.result = confirm
				view.stop()

		click.followup.send = followup
		await command.callback(SuggestionCommands(None), click, *args, **options)
		return "\n".join(click.answers + answers)

	async def test_decide_in_the_post_or_from_elsewhere(self) :
		await self.post()
		answer = await self.run_command(SuggestionCommands.approve, "Yes", channel=self.thread)
		self.assertEqual(answer, f"<#{POST}> is now **Approved**.")
		self.dm_error = http_error(403)
		answer = await self.run_command(SuggestionCommands.deny, "No", post=self.thread)
		self.assertIn("⚠️ The author wasn't told", answer)
		await self.run_command(SuggestionCommands.implement, "Done", post=self.thread)
		self.assertEqual(self.rows.get(POST).status, IMPLEMENTED)
		self.assertIn("already marked", await self.run_command(SuggestionCommands.implement, "Done", post=self.thread))
		self.assertIn("Use this in a suggestion", await self.run_command(SuggestionCommands.approve, "Yes"))

	async def test_who_may_decide(self) :
		await self.post()
		for command in (SuggestionCommands.approve, SuggestionCommands.deny, SuggestionCommands.implement) :
			check, = command.checks
			self.assertTrue(check(self.click(STAFF)))
			self.assertFalse(check(self.click(MEMBER)))
		StaffScopes._cache[GUILD] = (StaffScopes.Group(STAFF_ROLE, "moderator", frozenset({StaffScopes.DECIDE_SUGGESTIONS}),
		                                               frozenset({OTHER_FORUM})),)
		answer = await self.run_command(SuggestionCommands.approve, "Yes", post=self.thread, user=STAFF)
		self.assertIn("can't decide", answer)
		self.assertEqual(self.rows.get(POST).status, PENDING)

	async def setup_forum(self, forum, **options) :
		saved = lambda guild_id, key, value, overwrite : self.config.update({key : value})
		with patch.object(ConfigData(), "add_key", side_effect=saved) :
			answer = await self.run_command(SuggestionCommands.setup_forum, forum, **options)
		self.close_queue()
		return answer

	async def test_set_up_offers_the_missing_tags(self) :
		forum = self.make_forum(OTHER_FORUM, "UI", "pending")
		create = self.start(patch.object(discord.ForumChannel, "create_tag", AsyncMock()))
		answer = await self.setup_forum(forum, confirm=False)
		self.assertIn("**Approved**, **Denied**, **Implemented**. Shall I create them?", answer)
		create.assert_not_awaited()
		self.assertEqual(self.config[ConfigMapping.SUGGESTION_FORUM], str(OTHER_FORUM))
		self.assertIn("The tags are there", await self.setup_forum(forum, confirm=True))
		self.assertEqual([call.kwargs["name"] for call in create.await_args_list], ["Approved", "Denied", "Implemented"])
		self.assertTrue(all(call.kwargs["moderated"] for call in create.await_args_list))
		create.side_effect = http_error(403)
		self.assertIn("Manage Channels", await self.setup_forum(forum, confirm=True))
		self.assertNotIn("Shall I", await self.setup_forum(self.forum))

	async def test_set_up_refuses_what_would_not_work(self) :
		del self.config[ConfigMapping.SUGGESTION_FORUM]
		self.config[ConfigMapping.IGNORED_CHANNELS] = str(FORUM)
		self.assertIn("I ignore", await self.setup_forum(self.forum))
		del self.config[ConfigMapping.IGNORED_CHANNELS]
		self.server.permit(BOT_ROLE, **{name : on for name, on in NEEDED.items() if name != "manage_threads"})
		with patch.object(PermissionNotice, "respond", AsyncMock()) as respond :
			await self.setup_forum(self.forum)
		self.assertIn("manage_threads", respond.await_args.kwargs["missing"])
		self.assertNotIn(ConfigMapping.SUGGESTION_FORUM, self.config)

	async def test_stop(self) :
		await self.post()
		with patch.object(ConfigData(), "remove_key", side_effect=lambda guild_id, key : self.config.pop(key)) :
			self.assertIn("no longer suggestions", await self.run_command(SuggestionCommands.stop))
		self.close_queue()
		self.assertIn("There is no", await self.run_command(SuggestionCommands.stop))
		self.assertEqual(await Suggestions.decide(self.thread, APPROVED, self.user(OWNER), "Still works"), [])


if __name__ == "__main__" :
	unittest.main()
