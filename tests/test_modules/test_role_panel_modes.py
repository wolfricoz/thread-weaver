"""Tests for picking roles on a panel (classes/roles/RolePicks.py, overhaul item 05-3).

Each mode does what was decided, a role is checked again when it's given, fast clicks never leave too many roles, and
the member always gets a private answer. The server and the clicks come from test_role_panels.py; its members' cached
roles never change, like discord.py's cache in the moment after a click.
"""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import discord

from classes.kernel import Modules, StaffScopes
from classes.kernel import Queue as queue_module
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogRouter
from classes.roles import RolePicks
from classes.roles.RolePicks import ADD_ONLY, DROPDOWN, MAX, REMOVE_ONLY, UNIQUE, choose
from database.transactions.StaffScopeTransactions import StaffScopeTransactions
from modules.RolePanels import RolePanelCommands
from tests.test_modules import test_role_panels as base
from tests.test_modules.test_role_panels import (ABOVE_BOT, BLUE, GREEN, GUILD, KEY, MEMBER, OWNER, RED, STAFF,
                                                 http_error)


class ModeTestCase(base.PanelTestCase) :
	"""Picks follow each other without the cooldown, which has its own tests."""

	def setUp(self) :
		super().setUp()
		patcher = patch.object(RolePicks, "COOLDOWN_SECONDS", 0)
		patcher.start()
		self.addCleanup(patcher.stop)

	@property
	def roles(self) -> list[int] :
		"""The member's roles, as Discord knows them."""
		return self.server.roles[MEMBER]

	def told_staff(self) -> str :
		return "\n".join(call.args[2].text for call in self.log.call_args_list if "⚠️" in call.args[2].text)


class TestModes(ModeTestCase) :

	async def test_normal(self) :
		panel = self.panel(RED, BLUE)
		await self.click(panel, "Red")
		await self.click(panel, "Blue")
		self.assertEqual(self.roles, [RED, BLUE])
		self.assertEqual((await self.click(panel, "Red")).answer, "Removed: **Red**")
		self.assertEqual(self.roles, [BLUE])

	async def test_unique(self) :
		self.server.roles[MEMBER] = [RED, GREEN, KEY]
		panel = self.panel(RED, BLUE, GREEN, mode=UNIQUE)
		self.assertEqual((await self.click(panel, "Blue")).answer, "Removed: **Red**, **Green**\nAdded: **Blue**")
		self.assertEqual(self.roles, [KEY, BLUE], "roles that aren't on the panel stay")
		await self.click(panel, "Blue")
		self.assertEqual(self.roles, [KEY])

	async def test_limit(self) :
		panel = self.panel(RED, BLUE, GREEN, mode=MAX, limit=2, style=DROPDOWN)
		await self.click(panel, "Red", "Blue")
		click = await self.click(panel, "Green")
		self.assertIn("at most 2", click.answer)
		self.assertIn("Nothing changed", click.answer)
		await self.click(panel, "Red", "Green")
		self.assertEqual(self.roles, [BLUE, GREEN], "swapping in one go fits")

	async def test_limit_that_was_lowered(self) :
		self.server.roles[MEMBER] = [RED, BLUE, GREEN]
		panel = self.panel(RED, BLUE, GREEN, KEY, mode=MAX, limit=1)
		self.assertIn("at most 1", (await self.click(panel, "Key")).answer)
		await self.click(panel, "Red")
		self.assertEqual(self.roles, [BLUE, GREEN], "removing always works")

	async def test_add_only_and_remove_only(self) :
		add, remove = self.panel(RED, mode=ADD_ONLY), self.panel(RED, mode=REMOVE_ONLY)
		self.assertIn("don't have", (await self.click(remove, "Red")).answer)
		await self.click(add, "Red")
		self.assertIn("already have", (await self.click(add, "Red")).answer)
		self.assertEqual(self.roles, [RED])
		await self.click(remove, "Red")
		self.assertEqual(self.roles, [])

	async def test_required_role(self) :
		panel = self.panel(RED, required=KEY)
		self.assertIn("need the **Key** role", (await self.click(panel, "Red")).answer)
		self.assertEqual(self.roles, [])
		self.roles.append(KEY)
		await self.click(panel, "Red")
		self.assertEqual(self.roles, [KEY, RED])
		self.guild._remove_role(KEY)
		self.assertIn("Nobody can use", (await self.click(panel, "Red")).answer)
		self.assertEqual(self.roles, [KEY, RED])
		self.assertIn("nobody can use it", self.told_staff())

	def test_several_picks_from_an_old_message(self) :
		"""The dropdown on a member's screen can be from before the panel became one-role."""
		self.assertIn("only have one", choose(UNIQUE, None, set(), [RED, BLUE]).refused)


class TestFastClicks(ModeTestCase) :

	async def test_two_clicks_waiting_in_the_queue(self) :
		for mode, limit, most in ((UNIQUE, None, 1), (MAX, 2, 2)) :
			self.server.roles[MEMBER] = []
			panel = self.panel(RED, BLUE, GREEN, mode=mode, limit=limit)
			clicks = [await self.click(panel, label, drain=False) for label in ("Red", "Blue", "Green")]
			self.assertEqual(len(Queue().high_priority_queue), 3)
			await self.drain()
			self.assertEqual(len(self.roles), most, mode)
			self.assertTrue(all(click.answer for click in clicks))

	async def test_two_clicks_at_the_same_moment(self) :
		"""Also when the queue lets two tasks run at once, as it does after it released one that hung."""
		async def slow(call, *args, **kwargs) :
			await asyncio.sleep(0.01)
			call(*args, **kwargs)

		http = self.server.state.http
		http.add_role = lambda *args, **kwargs : slow(self.server.add_role, *args, **kwargs)
		http.remove_role = lambda *args, **kwargs : slow(self.server.remove_role, *args, **kwargs)
		panel = self.panel(RED, BLUE, mode=UNIQUE)
		for label in ("Red", "Blue") :
			await self.click(panel, label, drain=False)
		await asyncio.gather(*(Queue().process() for _ in range(2)))
		self.assertEqual(self.roles, [BLUE])

	async def test_cooldown(self) :
		panel = self.panel(RED, BLUE)
		dropdown = self.panel(GREEN, style=DROPDOWN)
		with patch.object(RolePicks, "COOLDOWN_SECONDS", 3) :
			await self.click(panel, "Red")
			click = await self.click(panel, "Blue")
			self.assertIn("a bit fast", click.answer)
			self.assertIn("a bit fast", (await self.click(dropdown, "Green")).answer)
			await self.click(panel, "Blue", user=STAFF)
		self.assertEqual((self.roles, self.server.roles[STAFF][1 :]), ([RED], [BLUE]), "one member doesn't slow another")


class TestGiving(ModeTestCase) :

	async def test_a_role_that_got_staff_powers_later(self) :
		panel = self.panel(RED, BLUE, mode=UNIQUE)
		self.roles.append(BLUE)
		self.server.permit(RED, ban_members=True)
		click = await self.click(panel, "Red")
		self.assertIn("**Red** can't be given right now", click.answer)
		self.assertIn("Nothing changed", click.answer)
		self.assertNotIn("Ban", click.answer)
		self.assertEqual(self.roles, [BLUE], "the role they had isn't lost")
		self.assertIn("Ban", self.told_staff())

	async def test_a_role_that_got_a_staff_group_or_an_override_later(self) :
		panel = self.panel(RED)
		StaffScopeTransactions().set_role(GUILD, RED, StaffScopes.MODERATOR, "", None)
		StaffScopes.clear_cache()
		await self.click(panel, "Red")
		StaffScopeTransactions().remove_role(GUILD, RED)
		StaffScopes.clear_cache()
		self.server.override(base.CHANNEL, RED, manage_webhooks=True)
		await self.click(panel, "Red")
		self.assertEqual(self.roles, [])

	async def test_losing_a_role_with_powers_is_fine(self) :
		self.roles.append(RED)
		panel = self.panel(RED)
		self.server.permit(RED, administrator=True)
		self.assertEqual((await self.click(panel, "Red")).answer, "Removed: **Red**")

	async def test_role_above_the_bot(self) :
		panel = self.panel(ABOVE_BOT)
		for _ in range(2) :
			self.assertIn("can't be given", (await self.click(panel, "Above bot")).answer)
		self.assertEqual(self.notice.call_args.kwargs["missing"], ["manage_roles"])
		self.assertEqual(self.told_staff(), "", "the permission notice is enough")

	async def test_old_role_cant_be_removed(self) :
		"""Then the new one isn't given, or the member would have two."""
		self.roles.append(ABOVE_BOT)
		panel = self.panel(ABOVE_BOT, RED, mode=UNIQUE)
		click = await self.click(panel, "Red")
		self.assertIn("Nothing changed", click.answer)
		self.assertIn("didn't get **Red**", click.answer)
		self.assertEqual(self.roles, [ABOVE_BOT])

	async def test_discord_refuses(self) :
		panel = self.panel(RED, BLUE, GREEN, style=DROPDOWN)
		self.server.errors = {RED : http_error(403, discord.Forbidden), BLUE : http_error(503, discord.DiscordServerError)}
		click = await self.click(panel, "Red", "Blue", "Green")
		self.assertIn("Added: **Green**", click.answer)
		self.assertIn("can't change **Red**", click.answer)
		self.assertIn("couldn't change **Blue**", click.answer)
		self.assertEqual(self.roles, [GREEN])
		self.assertIn("Red", self.told_staff())

	async def test_the_answer_says_what_happened_before_a_failure(self) :
		self.roles.append(RED)
		panel = self.panel(RED, BLUE, mode=UNIQUE)
		self.server.errors = {BLUE : RuntimeError("bug")}
		with self.assertLogs(level="ERROR") :
			click = await self.click(panel, "Blue")
		self.assertIn("Removed: **Red**", click.answer)
		self.assertIn("couldn't finish", click.answer)

	async def test_discord_doesnt_say_who_the_member_is(self) :
		panel = self.panel(RED)
		self.server.state.http.get_member.side_effect = http_error(503, discord.DiscordServerError)
		self.assertIn("couldn't finish", (await self.click(panel, "Red")).answer)

	async def test_answer_when_the_queue_gives_up(self) :
		panel = self.panel(RED)

		async def hang(*args, **kwargs) :
			await asyncio.sleep(60)

		self.server.state.http.add_role = hang
		with patch.object(queue_module, "TASK_TIMEOUT", 0.05), self.assertLogs(level="ERROR") :
			click = await self.click(panel, "Red")
		self.assertIn("couldn't finish", click.answer)

	async def test_a_click_that_expired_changes_nothing(self) :
		panel = self.panel(RED)
		click = await self.click(panel, "Red", response=type("Late", (), {
			"is_done" : lambda self : False, "defer" : AsyncMock(side_effect=http_error(404, discord.NotFound))})())
		self.assertEqual((click.answers, self.roles), ([], []))

	async def test_a_dropdown_that_cant_be_drawn_again_still_works(self) :
		panel = self.panel(RED, style=DROPDOWN)
		with patch.object(base.Click, "_edit", side_effect=http_error(400)) :
			click = await self.click(panel, "Red")
		self.assertEqual((click.acknowledged, click.answer), ("defer", "Added: **Red**"))

	async def test_names_cant_ping_or_format(self) :
		panel = self.panel(RED)
		self.guild.get_role(RED).name = "@everyone **x**"
		self.assertNotIn("@everyone", (await self.click(panel, "Red")).answer)

	async def test_module_off(self) :
		panel = self.panel(RED)
		ConfigData().data[str(GUILD)] = {Modules.get(Modules.ROLES).key : "DISABLED"}
		self.assertIn("module is off", (await self.click(panel, "Red")).answer)
		self.assertEqual(self.roles, [])


class TestDeletedRoles(ModeTestCase) :

	async def delete_role(self, role_id) :
		role = self.guild.get_role(role_id)
		self.guild._remove_role(role_id)
		await RolePanelCommands(None).on_guild_role_delete(role)
		await self.drain()

	async def test_shown_as_unavailable_and_staff_hear_it(self) :
		panel = self.panel(RED, BLUE)
		self.panel(GREEN)
		await self.delete_role(RED)
		(_, changes), = self.edits
		self.assertEqual([b["label"] for b in changes["view"].to_components()[0]["components"]], ["Red (unavailable)", "Blue"])
		self.assertIn("**Red** was deleted", self.told_staff())
		await self.click(panel, "Blue")
		self.assertEqual(self.roles, [BLUE])

	async def test_required_role_deleted(self) :
		self.panel(RED, required=KEY)
		await self.delete_role(KEY)
		self.assertIn("nobody can use it", self.told_staff())

	async def test_deleted_while_the_bot_was_down(self) :
		panel, buttons = self.panel(RED, BLUE, style=DROPDOWN), self.panel(RED, BLUE)
		self.guild._remove_role(RED)
		click = await self.click(panel, "Red (unavailable)")
		self.assertIn("**Red** no longer exists", click.answer)
		click = await self.click(buttons, "Blue")
		self.assertIn("view", click.acknowledged, "the panel is drawn again")

	async def test_taken_off_the_panel_before_the_click(self) :
		panel = self.panel(RED, BLUE)
		click = await self.click(panel, "Red", drain=False)
		self.rows.remove_option(panel.id, self.rows.options(panel.id)[0].id)
		await self.drain()
		self.assertIn("no longer on this panel", click.answer)
		self.assertEqual(self.roles, [])

	async def test_nothing_while_the_module_is_off(self) :
		self.panel(RED)
		ConfigData().data[str(GUILD)] = {Modules.get(Modules.ROLES).key : "DISABLED"}
		await self.delete_role(RED)
		self.assertEqual((self.edits, self.told_staff()), ([], ""))

	async def test_without_a_log_the_maker_gets_a_dm_once_a_day(self) :
		panel = self.panel(RED)
		self.rows.update(panel.id, created_by=STAFF)
		panel = self.rows.get(panel.id)
		sent = []

		async def send(member, text, allowed_mentions) :
			sent.append((member.id, text))

		with patch.object(LogRouter, "post", return_value=False), patch.object(discord.Member, "send", send, create=True) :
			for _ in range(2) :
				RolePicks.tell_staff(self.guild, panel, RED, "It broke.")
			await self.drain()
			self.assertEqual([member_id for member_id, _ in sent], [STAFF])
			self.assertIn("**Test**", sent[0][1])
			self.server.permit(base.STAFF_ROLE)  # no longer staff: the owner hears it
			RolePicks.tell_staff(self.guild, panel, BLUE, "It broke.")
			await self.drain()
		self.assertEqual(sent[-1][0], OWNER)


if __name__ == "__main__" :
	unittest.main()
