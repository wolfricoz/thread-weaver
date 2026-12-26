"""Tests for api/tickets.py and api/engagement.py (overhaul item 11-3): ticket panels, ticket types, modmail, counting,
suggestions and the starboard from the dashboard."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from classes.automation import Embeds
from classes.engagement import Counting
from classes.kernel import StaffScopes
from classes.kernel.ConfigData import ConfigData
from database.transactions.CountingTransactions import CountingTransactions
from database.transactions.StaffScopeTransactions import StaffScopeTransactions
from database.transactions.TicketTransactions import TicketTransactions
from resources.configs.ConfigMapping import ConfigMapping
from tests.test_modules.api_helpers import BOT, FORUM, GUILD, HIGH_ROLE, MEMBER, OTHER, OTHER_FORUM, OTHER_ROLE, \
	OTHER_TEXT, ROLE, STAFF, STAFF_ROLE, SetupApiTestCase, SetupApiTests, TEXT, VOICE, channel

TICKETS, FUN = f"/tickets/{GUILD}", f"/engagement/{GUILD}"
SEE = discord.Permissions(view_channel=True, send_messages=True, send_messages_in_threads=True)


def open_to(*role_ids) :
	"""permissions_for() of a channel that only these roles can see. Members have the permissions of their roles."""

	def permissions_for(who) :
		if isinstance(who, discord.Role) :
			return SEE if who.id in role_ids else discord.Permissions.none()
		return discord.Permissions.all() if who.id == BOT else who.guild_permissions

	return permissions_for


def ticket_type(panel_id=1, **changes) :
	return {"panel_id" : panel_id, "name" : "Report", "staff_role_id" : str(STAFF_ROLE), "channel_id" : str(TEXT)} | changes


class TicketCase :
	"""Two servers where tickets can be set up."""

	def prepare(self) :
		for guild, base in ((self.guild, 0), (self.other, 1000)) :
			for found in guild.channels :
				found.permissions_for = open_to(STAFF_ROLE + base)
			guild.get_channel(TEXT + base).is_news = lambda : False
			guild.get_channel(FORUM + base).is_media = lambda : False
			guild.get_channel(FORUM + base).flags = SimpleNamespace(require_tag=False)
			self.message = SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())
			text = guild.get_channel(TEXT + base)
			text.send = AsyncMock(return_value=SimpleNamespace(id=777, jump_url="https://discord.com/x"))
			text.get_partial_message = lambda message_id : self.message


class TestTicketRoutes(TicketCase, SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("tickets_router",)
	CALLS = [
		("GET", TICKETS, None), ("POST", f"{TICKETS}/panels", {"channel_id" : str(TEXT)}),
		("PUT", f"{TICKETS}/panels/1", {"text" : "Hi"}), ("DELETE", f"{TICKETS}/panels/1", None),
		("POST", f"{TICKETS}/panels/1/post", {}), ("POST", f"{TICKETS}/types", ticket_type()),
		("PUT", f"{TICKETS}/types/1", {"name" : "Help"}), ("DELETE", f"{TICKETS}/types/1", None),
		("PUT", f"{TICKETS}/modmail", {"staff_role_id" : str(STAFF_ROLE), "channel_id" : str(TEXT)}),
		("DELETE", f"{TICKETS}/modmail", None)]
	FOREIGN = [
		("POST", f"{TICKETS}/panels", {"channel_id" : OTHER_TEXT}), ("POST", f"{TICKETS}/panels", {"channel_id" : TEXT, "embed_id" : 1}),
		("PUT", f"{TICKETS}/panels/1", {"text" : "Mine"}), ("DELETE", f"{TICKETS}/panels/1", None), ("POST", f"{TICKETS}/panels/1/post", {}),
		("PUT", f"{TICKETS}/panels/2", {"embed_id" : 1}), ("POST", f"{TICKETS}/panels/2/post", {"channel_id" : OTHER_TEXT}),
		("POST", f"{TICKETS}/types", ticket_type(1)), ("POST", f"{TICKETS}/types", ticket_type(2, staff_role_id=OTHER_ROLE)),
		("POST", f"{TICKETS}/types", ticket_type(2, channel_id=OTHER_TEXT)),
		("PUT", f"{TICKETS}/types/1", {"name" : "Mine"}), ("DELETE", f"{TICKETS}/types/1", None),
		("PUT", f"{TICKETS}/types/2", {"panel_id" : 1}), ("PUT", f"{TICKETS}/types/2", {"staff_role_id" : OTHER_ROLE}),
		("PUT", f"{TICKETS}/types/2", {"channel_id" : OTHER_FORUM}),
		("PUT", f"{TICKETS}/modmail", {"staff_role_id" : OTHER_ROLE}), ("PUT", f"{TICKETS}/modmail", {"channel_id" : OTHER_TEXT}),
		("PUT", f"{TICKETS}/modmail", {"panel_id" : 1})]

	def setUp(self) :
		super().setUp()
		self.prepare()

	def make_foreign(self) :
		Embeds.create(OTHER, "theirs", {"title" : "Theirs"}, created_by=None)
		self.ok("POST", f"/tickets/{OTHER}/panels", {"channel_id" : OTHER_TEXT})
		self.ok("POST", f"/tickets/{OTHER}/types", ticket_type(1, staff_role_id=STAFF_ROLE + 1000, channel_id=OTHER_TEXT))
		self.assertEqual(self.panel(), "2")
		self.assertEqual(self.ok("POST", f"{TICKETS}/types", ticket_type(2))["id"], "2")

	def foreign_state(self) :
		self.assertFalse(self.ok("GET", TICKETS)["modmail"]["enabled"])
		return self.ok("GET", TICKETS), self.ok("GET", f"/tickets/{OTHER}")

	def panel(self, **changes) :
		return self.ok("POST", f"{TICKETS}/panels", {"channel_id" : str(TEXT)} | changes)["id"]

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_tickets_from_start_to_end(self) :
		panel = self.panel()
		path = f"{TICKETS}/panels/{panel}"
		self.refused("POST", f"{path}/post", {}, says="Add a ticket type first")
		made = self.ok("POST", f"{TICKETS}/types", ticket_type(panel, emoji="🚨", opening_message="Tell us", questions=[
			{"question" : "Who?"}, {"question" : "When?", "required" : False}]))
		self.assertEqual({key : made[key] for key in ("name", "emoji", "private", "questions", "opening_message", "problem", "modmail")}, {
			"name"            : "Report", "emoji" : "🚨", "private" : True, "opening_message" : "Tell us", "problem" : None, "modmail" : False,
			"questions"       : [{"question" : "Who?", "required" : True}, {"question" : "When?", "required" : False}]})
		self.assertIn("private threads for the member and @role302", made["note"])
		answer = self.ok("POST", f"{path}/post", {})
		self.assertEqual((answer["message_id"], len(answer["types"])), ("777", 1))
		embed = Embeds.create(GUILD, "tickets", {"title" : "Help"}, created_by=None)
		answer = self.ok("PUT", path, {"embed_id" : str(embed.id)})
		self.assertEqual((answer["text"], answer["embed_id"]), (None, str(embed.id)), "both are replaced")
		self.assertIn("up to date", answer["message"])
		changed = self.ok("PUT", f"{TICKETS}/types/{made['id']}", {"emoji" : None, "questions" : []})
		self.assertEqual((changed["emoji"], changed["questions"], changed["opening_message"]), (None, [], "Tell us"))
		self.assertEqual(self.ok("PUT", f"{TICKETS}/types/{made['id']}", {"opening_message" : ""})["opening_message"], None)
		second = self.panel(text="More")
		self.assertEqual(self.ok("PUT", f"{TICKETS}/types/{made['id']}", {"panel_id" : second})["panel_id"], second)
		self.ok("DELETE", f"{TICKETS}/types/{made['id']}")
		self.ok("DELETE", path)
		self.message.delete.assert_awaited_once()
		self.assertEqual([panel["id"] for panel in self.ok("GET", TICKETS)["panels"]], [second])

	def test_ticket_refusals(self) :
		panel = self.panel()
		for changes, says in (({"name" : " "}, "1 to 40"), ({"name" : "x" * 41}, ""), ({"emoji" : "abc"}, "isn't an emoji"),
		                      ({"staff_role_id" : GUILD}, "Pick a staff role"), ({"staff_role_id" : ROLE}, "needs View Channel"),
		                      ({"questions" : [{"question" : "x"}] * 6}, ""), ({"questions" : [{"question" : "x" * 101}]}, ""),
		                      ({"opening_message" : "x" * 1001}, ""), ({"public" : "yes"}, "")) :
			with self.subTest(changes) :
				self.refused("POST", f"{TICKETS}/types", ticket_type(panel, **changes), says=says)
		self.refused("POST", f"{TICKETS}/types", ticket_type(panel, channel_id=VOICE), status=404)
		self.refused("POST", f"{TICKETS}/panels", {"channel_id" : TEXT, "text" : "x" * 2001})
		self.refused("PUT", f"{TICKETS}/panels/{panel}", {}, says="Fill in")
		kind = self.ok("POST", f"{TICKETS}/types", ticket_type(panel))["id"]
		self.refused("POST", f"{TICKETS}/types", ticket_type(panel), says="already is a ticket type")
		self.refused("PUT", f"{TICKETS}/types/{kind}", {}, says="something to change")
		self.guild.get_channel(FORUM).permissions_for = open_to(GUILD, STAFF_ROLE)
		self.refused("PUT", f"{TICKETS}/types/{kind}", {"channel_id" : FORUM}, says="everyone could read these tickets")
		answer = self.ok("PUT", f"{TICKETS}/types/{kind}", {"channel_id" : FORUM, "public" : True})
		self.assertFalse(answer["private"])
		self.assertIn("not private", answer["note"])
		with patch.object(TicketTransactions, "count_open", lambda *_ : 2) :
			self.refused("DELETE", f"{TICKETS}/types/{kind}", says="2 open ticket")
			self.refused("DELETE", f"{TICKETS}/panels/{panel}", says="2 open ticket")

	def test_modmail(self) :
		self.refused("PUT", f"{TICKETS}/modmail", {"staff_role_id" : STAFF_ROLE}, says="Pick a staff role and a channel")
		answer = self.ok("PUT", f"{TICKETS}/modmail", {"staff_role_id" : STAFF_ROLE, "channel_id" : TEXT, "anonymous" : True})
		self.assertEqual((answer["anonymous"], answer["type"]["panel_id"], answer["type"]["modmail"]), (True, None, True))
		found = self.ok("GET", TICKETS)
		self.assertEqual((found["modmail"]["type_id"], found["without_panel"][0]["name"]), (answer["type"]["id"], "Contact staff"))
		panel = self.panel()
		self.assertEqual(self.ok("PUT", f"{TICKETS}/modmail", {"panel_id" : panel})["type"]["panel_id"], panel)
		self.assertFalse(self.ok("PUT", f"{TICKETS}/modmail", {"anonymous" : False})["anonymous"])
		self.refused("PUT", f"{TICKETS}/modmail", {}, says="something to change")
		self.ok("DELETE", f"{TICKETS}/modmail")
		self.refused("DELETE", f"{TICKETS}/modmail", says="already off")

	def test_a_staff_group_with_channels(self) :
		far = channel(self.guild, discord.TextChannel, 250)
		far.is_news, far.permissions_for = lambda : False, open_to(STAFF_ROLE)
		panel = self.panel(channel_id=250)
		kind = self.ok("POST", f"{TICKETS}/types", ticket_type(panel, channel_id=250))["id"]
		StaffScopeTransactions().set_role(GUILD, ROLE, "moderator", commands="tickets.manage", channels=str(TEXT))
		StaffScopes.clear_cache()
		self.refused("PUT", f"{TICKETS}/panels/{panel}", {"text" : "Mine"}, user=MEMBER, says="can't change panels in #channel250")
		self.refused("DELETE", f"{TICKETS}/panels/{panel}", user=MEMBER, says="can't change panels")
		self.refused("PUT", f"{TICKETS}/types/{kind}", {"name" : "Mine"}, user=MEMBER, says="can't change ticket types")
		self.refused("DELETE", f"{TICKETS}/types/{kind}", user=MEMBER, says="can't change ticket types")
		self.refused("POST", f"{TICKETS}/panels", {"channel_id" : 250}, user=MEMBER, says="can't make panels")
		self.ok("POST", f"{TICKETS}/panels", {"channel_id" : TEXT}, user=MEMBER)


class TestEngagementRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("engagement_router",)
	CALLS = [
		("GET", FUN, None), ("POST", f"{FUN}/counting", {"channel_id" : str(TEXT)}), ("PUT", f"{FUN}/counting/{TEXT}", {"count" : 5}),
		("DELETE", f"{FUN}/counting/{TEXT}", None), ("PUT", f"{FUN}/suggestions", {"forum_id" : str(FORUM)}),
		("POST", f"{FUN}/suggestions/tags", None), ("DELETE", f"{FUN}/suggestions", None),
		("PUT", f"{FUN}/starboard", {"channel_id" : str(TEXT)}), ("DELETE", f"{FUN}/starboard", None)]
	FOREIGN = [
		("POST", f"{FUN}/counting", {"channel_id" : OTHER_TEXT}), ("POST", f"{FUN}/counting", {"channel_id" : TEXT, "ruined_role_id" : OTHER_ROLE}),
		("PUT", f"{FUN}/counting/{OTHER_TEXT}", {"count" : 5}), ("DELETE", f"{FUN}/counting/{OTHER_TEXT}", None),
		("PUT", f"{FUN}/suggestions", {"forum_id" : OTHER_FORUM}), ("PUT", f"{FUN}/starboard", {"channel_id" : OTHER_TEXT})]

	def make_foreign(self) :
		self.ok("POST", f"/engagement/{OTHER}/counting", {"channel_id" : OTHER_TEXT})
		self.ok("PUT", f"/engagement/{OTHER}/suggestions", {"forum_id" : OTHER_FORUM})
		self.ok("PUT", f"/engagement/{OTHER}/starboard", {"channel_id" : OTHER_TEXT})

	def foreign_state(self) :
		answer = self.ok("GET", FUN)
		self.assertEqual((answer["counting"], answer["suggestions"]["forum_id"], answer["starboard"]["channel_id"]), ([], None, None))
		return self.ok("GET", f"/engagement/{OTHER}")

	def tearDown(self) :
		Counting.forget()
		super().tearDown()

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_counting(self) :
		made = self.ok("POST", f"{FUN}/counting", {"channel_id" : str(TEXT), "mode" : "delete", "ruined_role_id" : str(ROLE)})
		self.assertEqual(made, {"channel_id" : str(TEXT), "mode" : "delete", "ruined_role_id" : str(ROLE), "count" : 0, "high_score" : 0})
		self.assertIn(TEXT, Counting.channels())
		self.refused("POST", f"{FUN}/counting", {"channel_id" : TEXT}, says="already count in #channel201")
		path = f"{FUN}/counting/{TEXT}"
		CountingTransactions().count(TEXT, 1, MEMBER, 900)
		changed = self.ok("PUT", path, {"mode" : "reset", "ruined_role_id" : None, "count" : 41})
		self.assertEqual((changed["mode"], changed["ruined_role_id"], changed["count"], changed["high_score"]), ("reset", None, 41, 1))
		self.assertNotIn(str(MEMBER), str(self.ok("GET", FUN)), "not who counted last")
		for body in ({"count" : -1}, {"count" : 10 ** 15 + 1}, {"mode" : "nope"}) :
			self.refused("PUT", path, body)
		self.refused("PUT", path, {"ruined_role_id" : HIGH_ROLE}, user=STAFF, says="not below your highest role")
		self.ok("DELETE", path)
		self.refused("DELETE", path, status=404)

	def test_suggestions(self) :
		self.refused("POST", f"{FUN}/suggestions/tags", says="no suggestions forum")
		answer = self.ok("PUT", f"{FUN}/suggestions", {"forum_id" : str(FORUM)})
		self.assertEqual(answer, {"forum_id" : str(FORUM), "missing_tags" : ["Pending", "Approved", "Denied", "Implemented"]})
		self.assertEqual(self.ok("POST", f"{FUN}/suggestions/tags")["missing_tags"], [])
		self.assertEqual(self.ok("DELETE", f"{FUN}/suggestions")["forum_id"], None)
		self.refused("DELETE", f"{FUN}/suggestions", says="no suggestions forum")
		ConfigData().add_to_id_list(GUILD, ConfigMapping.IGNORED_CHANNELS, FORUM)
		self.refused("PUT", f"{FUN}/suggestions", {"forum_id" : FORUM}, says="I ignore #channel202")
		self.refused("PUT", f"{FUN}/suggestions", {"forum_id" : TEXT}, status=404)

	def test_the_starboard(self) :
		answer = self.ok("PUT", f"{FUN}/starboard", {"channel_id" : str(TEXT), "stars" : 7, "emoji" : "❤️"})
		self.assertEqual(answer, {"channel_id" : str(TEXT), "stars" : 7, "emoji" : "❤️"})
		self.assertEqual(self.ok("PUT", f"{FUN}/starboard", {"channel_id" : TEXT})["stars"], 7, "what isn't sent stays")
		for body in ({"stars" : 0}, {"stars" : 1001}, {"emoji" : "star"}) :
			self.refused("PUT", f"{FUN}/starboard", {"channel_id" : TEXT} | body)
		self.assertEqual(self.ok("DELETE", f"{FUN}/starboard"), {"channel_id" : None, "stars" : 3, "emoji" : "⭐"})
		self.refused("DELETE", f"{FUN}/starboard", says="no starboard")

	def test_missing_permissions_and_channels(self) :
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions(
			view_channel=True) if who.id == BOT else who.guild_permissions
		for method, path in (("POST", "counting"), ("PUT", "starboard")) :
			self.refused(method, f"{FUN}/{path}", {"channel_id" : TEXT}, says="I need these permissions in #channel201")
		StaffScopeTransactions().set_role(GUILD, ROLE, "moderator", commands="engagement.manage", channels=str(VOICE))
		StaffScopes.clear_cache()
		self.refused("POST", f"{FUN}/counting", {"channel_id" : TEXT}, user=MEMBER, says="You can't set up counting")
		self.refused("PUT", f"{FUN}/starboard", {"channel_id" : TEXT}, user=MEMBER, says="You can't set up a starboard")
		self.refused("PUT", f"{FUN}/suggestions", {"forum_id" : FORUM}, user=MEMBER, says="You can't set up suggestions")
		self.ok("GET", FUN, user=MEMBER)


if __name__ == "__main__" :
	unittest.main()
