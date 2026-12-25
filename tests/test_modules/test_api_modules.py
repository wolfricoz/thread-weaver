"""Tests for api/feeds.py, api/boosts.py, api/utility.py and api/analytics.py (overhaul item 11-3): feeds, what boosters
get, sticky messages, scheduled locks and the weekly digest from the dashboard. Also: the list of routes in api/__init__.py
is complete. The other modules have a test file each: test_api_forums, _moderation, _logging and _tickets."""
import re
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import api
from classes.analytics import Digest
from classes.automation import Embeds
from classes.automod import Engine
from classes.boosts import CustomRoles, ReadyRoles, ThankYou
from classes.feeds import Feeds
from classes.feeds.SafeFetch import FetchError
from classes.feeds.Source import Found
from classes.feeds.sources import SOURCES
from classes.kernel import Scheduler, StaffScopes
from classes.kernel.AccessControl import AccessControl
from classes.safety import Lockdown
from classes.utility import LockSchedules, Sticky
from database.transactions.FeedTransactions import FeedTransactions
from database.transactions.StaffScopeTransactions import StaffScopeTransactions
from tests.test_modules.api_helpers import BOT, CATEGORY, FORUM, GUILD, HIGH_ROLE, MEMBER, OTHER, OTHER_FORUM, \
	OTHER_ROLE, OTHER_TEXT, OWNER, ROLE, STAFF, SetupApiTestCase, SetupApiTests, TEXT, VOICE, channel
from tests.test_modules.test_feed_poller import FakeSource, news

FEEDS, BOOSTS = f"/feeds/{GUILD}", f"/boosts/{GUILD}"
STICKY, LOCKS, DIGEST = f"/utility/{GUILD}/sticky", f"/utility/{GUILD}/locks", f"/analytics/{GUILD}/digest"
SECRET = "https://example.com/feed?key=hush"


def only_here(scope, channel_id) :
	"""MEMBER may do this in one channel only."""
	StaffScopeTransactions().set_role(GUILD, ROLE, "moderator", commands=scope, channels=str(channel_id))
	StaffScopes.clear_cache()


def new_feed(**changes) :
	return {"source" : "rss", "link" : SECRET, "channel_id" : str(TEXT)} | changes


class TestFeedRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("feeds_router",)
	CALLS = [("GET", FEEDS, None), ("POST", FEEDS, new_feed()), ("PUT", f"{FEEDS}/1", {"paused" : True}),
	         ("DELETE", f"{FEEDS}/1", None)]
	FOREIGN = [
		("POST", FEEDS, new_feed(channel_id=OTHER_TEXT)), ("POST", FEEDS, new_feed(role_id=OTHER_ROLE)),
		("PUT", f"{FEEDS}/1", {"paused" : True}), ("DELETE", f"{FEEDS}/1", None),
		("PUT", f"{FEEDS}/2", {"channel_id" : OTHER_TEXT}), ("PUT", f"{FEEDS}/2", {"role_id" : OTHER_ROLE})]

	def setUp(self) :
		super().setUp()
		Feeds.reset()
		self.source = FakeSource()
		self.source.resolve = self.resolve
		self.enterContext(patch.dict(SOURCES, {"rss" : self.source}))

	async def resolve(self, link) :
		if "example.com" not in link :
			raise FetchError("Nothing there.")
		return Found(link, "Some `news`", news("two", "one"))

	def make_foreign(self) :
		self.ok("POST", f"/feeds/{OTHER}", new_feed(channel_id=OTHER_TEXT))
		self.ok("POST", FEEDS, new_feed())

	def foreign_state(self) :
		return self.ok("GET", FEEDS)["feeds"], self.ok("GET", f"/feeds/{OTHER}")["feeds"]

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_a_feed_from_start_to_end(self) :
		made = self.ok("POST", FEEDS, new_feed(role_id=str(ROLE), message="New: {title}"))
		self.assertEqual({key : made[key] for key in ("id", "source", "name", "channel_id", "role_id", "message", "paused", "waiting")}, {
			"id"      : "1", "source" : "rss", "name" : "Some `news`", "channel_id" : str(TEXT), "role_id" : str(ROLE),
			"message" : "New: {title}", "paused" : None, "waiting" : False})
		self.assertNotIn("hush", str(made) + str(self.ok("GET", FEEDS)), "an address can hold a key")
		self.assertEqual(FeedTransactions().get(1).created_by, OWNER)
		self.assertEqual(self.ok("PUT", f"{FEEDS}/1", {"paused" : True})["paused"], "staff")
		changed = self.ok("PUT", f"{FEEDS}/1", {"role_id" : None, "message" : None, "paused" : False})
		self.assertEqual((changed["role_id"], changed["message"], changed["paused"]), (None, None, None))
		self.refused("PUT", f"{FEEDS}/1", {}, says="something to change")
		self.ok("DELETE", f"{FEEDS}/1")
		self.assertEqual(self.ok("GET", FEEDS)["feeds"], [])

	def test_refusals(self) :
		for changes, says in (({"link" : "https://nothing.test"}, "Nothing there"), ({"link" : "x" * 2001}, ""), ({"source" : "x"}, ""),
		                      ({"message" : "x" * 1001}, ""), ({"role_id" : GUILD}, "can't ping @everyone")) :
			with self.subTest(changes) :
				self.refused("POST", FEEDS, new_feed(**changes), says=says)
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions(view_channel=True, manage_guild=True)
		self.refused("POST", FEEDS, new_feed(), says="I need these permissions in #channel201")
		self.refused("POST", FEEDS, new_feed(role_id=ROLE), says="")

	def test_a_role_that_the_member_cant_mention(self) :
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions.all() if who.id == BOT \
			else discord.Permissions(view_channel=True, manage_guild=True)
		self.refused("POST", FEEDS, new_feed(role_id=ROLE), says="You can't mention @role301")

	def test_a_staff_group_with_channels(self) :
		channel(self.guild, discord.TextChannel, 250)
		self.ok("POST", FEEDS, new_feed(channel_id=250))
		only_here("feeds.manage", TEXT)
		self.refused("PUT", f"{FEEDS}/1", {"paused" : True}, user=MEMBER, says="can't change feeds in #channel250")
		self.refused("DELETE", f"{FEEDS}/1", user=MEMBER, says="can't change feeds")
		self.refused("POST", FEEDS, new_feed(channel_id=250), user=MEMBER, says="can't set up feeds")
		self.ok("POST", FEEDS, new_feed(), user=MEMBER)
		self.refused("PUT", f"{FEEDS}/2", {"channel_id" : 250}, user=MEMBER, says="can't set up feeds")


class TestBoostRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("boosts_router",)
	CALLS = [("GET", BOOSTS, None), ("PUT", f"{BOOSTS}/roles", {"role_ids" : [str(ROLE)]}),
	         ("PUT", f"{BOOSTS}/thank-you", {"channel_id" : str(TEXT)}), ("PUT", f"{BOOSTS}/own-roles", {"role_id" : str(ROLE)}),
	         ("PUT", f"{BOOSTS}/ready-roles", {"role_ids" : []})]
	FOREIGN = [
		("PUT", f"{BOOSTS}/roles", {"role_ids" : [ROLE, OTHER_ROLE]}), ("PUT", f"{BOOSTS}/thank-you", {"channel_id" : OTHER_TEXT}),
		("PUT", f"{BOOSTS}/thank-you", {"message" : {"embed_id" : 1}}), ("PUT", f"{BOOSTS}/own-roles", {"role_id" : OTHER_ROLE}),
		("PUT", f"{BOOSTS}/ready-roles", {"role_ids" : [OTHER_ROLE]})]

	def setUp(self) :
		super().setUp()
		for guild in (self.guild, self.other) :
			guild.premium_subscribers, guild.premium_subscription_count, guild.premium_tier = [], 0, 0

	def make_foreign(self) :
		Embeds.create(OTHER, "theirs", {"title" : "Theirs"}, created_by=None)
		self.ok("PUT", f"/boosts/{OTHER}/roles", {"role_ids" : [OTHER_ROLE]})

	def foreign_state(self) :
		return self.ok("GET", BOOSTS), self.ok("GET", f"/boosts/{OTHER}")

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_extra_roles(self) :
		answer = self.ok("PUT", f"{BOOSTS}/roles", {"role_ids" : [str(ROLE), str(ROLE)]})
		self.assertEqual(answer["roles"], [{"role_id" : str(ROLE), "problem" : None}])
		self.refused("PUT", f"{BOOSTS}/roles", {"role_ids" : [ROLE, HIGH_ROLE]}, user=STAFF, says="not below your highest role")
		self.refused("PUT", f"{BOOSTS}/roles", {"role_ids" : [ROLE] * 26})
		self.guild.get_role(ROLE)._permissions = discord.Permissions(manage_guild=True).value
		self.ok("PUT", f"{BOOSTS}/roles", {"role_ids" : []})
		self.refused("PUT", f"{BOOSTS}/roles", {"role_ids" : [ROLE]}, says="too powerful")
		self.assertEqual(self.ok("GET", BOOSTS)["roles"], [])

	def test_roles_to_pick_from(self) :
		path = f"{BOOSTS}/ready-roles"
		self.assertEqual(self.ok("GET", BOOSTS)["ready_roles"], [])
		self.assertEqual(self.ok("PUT", path, {"role_ids" : [str(ROLE)]})["ready_roles"], [{"role_id" : str(ROLE), "problem" : None}])
		self.refused("PUT", f"{BOOSTS}/roles", {"role_ids" : [ROLE]}, says="one of the roles that boosters can pick")
		self.refused("PUT", path, {"role_ids" : [ROLE, HIGH_ROLE]}, user=STAFF, says="not below your highest role")
		self.refused("PUT", path, {"role_ids" : [ROLE] * 26})
		self.guild.get_role(ROLE)._permissions = discord.Permissions(manage_guild=True).value
		self.assertIn("too powerful", self.ok("GET", BOOSTS)["ready_roles"][0]["problem"])
		self.assertEqual(self.ok("PUT", path, {"role_ids" : []})["ready_roles"], [])
		self.refused("PUT", path, {"role_ids" : [ROLE]}, says="too powerful")
		self.assertEqual(ReadyRoles.roles(self.guild), [])

	def test_the_thank_you_message(self) :
		embed = Embeds.create(GUILD, "thanks", {"title" : "Thanks"}, created_by=None)
		path = f"{BOOSTS}/thank-you"
		found = self.ok("PUT", path, {"channel_id" : str(TEXT), "message" : {"text" : "yes", "embed_id" : str(embed.id)}})["thank_you"]
		self.assertEqual((found["channel_id"], found["message"]), (str(TEXT), {"text" : "yes", "embed_id" : str(embed.id)}))
		found = self.ok("PUT", path, {"channel_id" : None})["thank_you"]
		self.assertEqual((found["channel_id"], found["message"]["text"]), (None, "yes"), "the message stays")
		self.assertEqual(self.ok("PUT", path, {"message" : None})["thank_you"]["message"], {"text" : None, "embed_id" : None})
		self.refused("PUT", path, {}, says="something to change")
		self.refused("PUT", path, {"message" : {"text" : "x" * (ThankYou.MAX_TEXT + 1)}})
		self.refused("PUT", path, {"channel_id" : VOICE}, status=404)
		only_here("boosts.manage", VOICE)
		self.refused("PUT", path, {"channel_id" : TEXT, "message" : {"text" : "Mine"}}, user=MEMBER, says="not allowed to do this in")
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions.none()
		self.refused("PUT", path, {"channel_id" : TEXT, "message" : {"text" : "Mine"}}, says="I need")
		self.assertIsNone(ThankYou.text(GUILD), "a refusal changes nothing")

	def test_own_roles_on_and_off(self) :
		path = f"{BOOSTS}/own-roles"
		self.assertEqual(self.ok("GET", BOOSTS)["own_roles"], {"enabled" : False, "role_id" : None, "existing" : 0, "problems" : []})
		found = self.ok("PUT", path, {"enabled" : True})["own_roles"]
		self.assertEqual((found["enabled"], len(found["problems"])), (True, 1), "there is no role to go under yet")
		self.refused("PUT", path, {"enabled" : False, "role_id" : HIGH_ROLE}, user=STAFF, says="not below your highest role")
		self.assertTrue(CustomRoles.is_on(GUILD), "a refusal changes nothing")
		found = self.ok("PUT", path, {"role_id" : str(ROLE)})["own_roles"]
		self.assertEqual((found["enabled"], found["role_id"]), (True, str(ROLE)), "what is left out stays")
		found = self.ok("PUT", path, {"enabled" : False})["own_roles"]
		self.assertEqual((found["enabled"], found["role_id"]), (False, str(ROLE)))
		self.refused("PUT", path, {"enabled" : None})

	def test_the_role_that_own_roles_go_under(self) :
		path = f"{BOOSTS}/own-roles"
		self.assertEqual(self.ok("PUT", path, {"role_id" : str(ROLE)})["own_roles"]["role_id"], str(ROLE))
		self.refused("PUT", path, {"role_id" : HIGH_ROLE}, user=STAFF, says="not below your highest role")
		self.refused("PUT", path, {"role_id" : GUILD}, says="everyone")
		self.refused("PUT", path, {})
		self.assertEqual(CustomRoles.anchor_id(GUILD), ROLE)
		self.assertIsNone(self.ok("PUT", path, {"role_id" : None})["own_roles"]["role_id"])


class TestUtilityRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("utility_router",)
	CALLS = [
		("GET", STICKY, None), ("PUT", f"{STICKY}/{TEXT}", {"text" : "Read the rules"}), ("DELETE", f"{STICKY}/{TEXT}", None),
		("GET", LOCKS, None), ("POST", LOCKS, {"channel_id" : str(TEXT), "lock" : "22:00", "unlock" : "07:00"}),
		("DELETE", f"{LOCKS}/1", None)]
	FOREIGN = [
		("PUT", f"{STICKY}/{OTHER_TEXT}", {"text" : "Mine"}), ("PUT", f"{STICKY}/{TEXT}", {"embed_id" : 1}),
		("DELETE", f"{STICKY}/{OTHER_TEXT}", None), ("DELETE", f"{LOCKS}/1", None),
		("POST", LOCKS, {"channel_id" : OTHER_FORUM, "lock" : "22:00", "unlock" : "07:00"})]

	def setUp(self) :
		super().setUp()
		Sticky.forget()
		self.addCleanup(Sticky.forget)
		self.addCleanup(Scheduler._queued.clear)
		self.apply = self.enterContext(patch.object(LockSchedules, "apply", AsyncMock(return_value=[])))
		self.enterContext(patch.object(Lockdown, "problems", MagicMock(return_value=[])))

	def make_foreign(self) :
		Embeds.create(OTHER, "theirs", {"title" : "Theirs"}, created_by=None)
		self.ok("PUT", f"/utility/{OTHER}/sticky/{OTHER_TEXT}", {"embed_id" : 1})
		self.ok("POST", f"/utility/{OTHER}/locks", self.hours(channel_id=OTHER_TEXT))

	def foreign_state(self) :
		self.assertEqual((self.ok("GET", STICKY)["messages"], self.ok("GET", LOCKS)["schedules"]), ([], []))
		schedule = self.ok("GET", f"/utility/{OTHER}/locks")["schedules"][0]
		return self.ok("GET", f"/utility/{OTHER}/sticky"), schedule["id"], schedule["channel_id"]

	@staticmethod
	def hours(**changes) :
		return {"channel_id" : str(TEXT), "lock" : "22:00", "unlock" : "07:00"} | changes

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_sticky_messages(self) :
		path, button = f"{STICKY}/{TEXT}", {"label" : "Rules", "link" : "https://example.com/rules"}
		made = self.ok("PUT", path, {"text" : "Read this", "buttons" : [button]})
		self.assertEqual(made, {"channel_id" : str(TEXT), "text" : "Read this", "embed_id" : None, "buttons" : [button], "active" : True})
		self.assertEqual(self.ok("PUT", path, {"text" : "Or this"})["buttons"], [])
		self.assertEqual([row["text"] for row in self.ok("GET", STICKY)["messages"]], ["Or this"])
		for body in ({}, {"text" : "x" * 2001}, {"text" : "x", "buttons" : [button] * 6}, {"text" : "x", "buttons" : [button | {"link" : "http://x.com"}]},
		             {"text" : "x", "buttons" : [button | {"label" : "x" * 81}]}, {"text" : "x", "buttons" : [button | {"link" : "javascript:x"}]}) :
			with self.subTest(body) :
				self.refused("PUT", path, body)
		self.refused("PUT", f"{STICKY}/{FORUM}", {"text" : "x"}, status=404)
		with patch.object(AccessControl(), "premium", []) :
			self.refused("PUT", path, {"text" : "x", "buttons" : [button]}, says="premium")
		self.ok("DELETE", path)
		self.refused("DELETE", path, status=404)
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions(view_channel=True, manage_messages=True)
		self.refused("PUT", path, {"text" : "x"}, says="I need these permissions in #channel201")

	def test_sticky_messages_of_a_staff_group_with_channels(self) :
		channel(self.guild, discord.TextChannel, 250)
		self.ok("PUT", f"{STICKY}/250", {"text" : "Far"})
		only_here("channels.sticky", TEXT)
		self.assertEqual(self.ok("GET", STICKY, user=MEMBER)["messages"], [])
		self.refused("PUT", f"{STICKY}/250", {"text" : "Mine"}, user=MEMBER, says="can't set up a sticky message in #channel250")
		self.refused("DELETE", f"{STICKY}/250", user=MEMBER, says="can't remove a sticky message")
		self.ok("PUT", f"{STICKY}/{TEXT}", {"text" : "Mine"}, user=MEMBER)

	def test_scheduled_locks(self) :
		made = self.ok("POST", LOCKS, self.hours(days=[4, 0, 0], lock_message="Good night"))
		self.assertEqual({key : made[key] for key in ("channel_id", "lock", "unlock", "days", "lock_message", "active", "problems")}, {
			"channel_id" : str(TEXT), "lock" : "22:00", "unlock" : "07:00", "days" : [0, 4], "lock_message" : "Good night", "active" : True,
			"problems"   : []})
		self.apply.assert_called_once_with(self.guild)
		self.assertEqual([row["id"] for row in self.ok("GET", LOCKS)["schedules"]], [made["id"]])
		for changes, says in (({"lock" : "25:00"}, "don't understand that time"), ({"days" : []}, ""), ({"days" : [7]}, ""),
		                      ({"unlock" : "22:00"}, "locked forever"), ({"lock_message" : "x" * 1001}, "")) :
			with self.subTest(changes) :
				self.refused("POST", LOCKS, self.hours(**changes), says=says)
		with patch.object(Engine, "text_problem", AsyncMock(return_value="It has a word.")) :
			self.refused("POST", LOCKS, self.hours(unlock_message="word"), says="I can't post that message: it has a word.")
		self.ok("DELETE", f"{LOCKS}/{made['id']}")
		self.assertEqual(self.apply.call_count, 2)
		self.refused("DELETE", f"{LOCKS}/{made['id']}", status=404)

	def test_scheduled_locks_of_a_staff_group_with_channels(self) :
		category = self.guild.get_channel(CATEGORY)
		category.channels = [self.guild.get_channel(TEXT), self.guild.get_channel(FORUM)]
		far = self.ok("POST", LOCKS, self.hours(channel_id=CATEGORY))["id"]
		only_here("channels.lock", TEXT)
		self.assertEqual(self.ok("GET", LOCKS, user=MEMBER)["schedules"], [])
		self.refused("POST", LOCKS, self.hours(channel_id=CATEGORY), user=MEMBER, says="You can't lock or unlock")
		self.refused("DELETE", f"{LOCKS}/{far}", user=MEMBER, says="You can't lock or unlock")
		self.ok("POST", LOCKS, self.hours(), user=MEMBER)


class TestDigestRoutes(SetupApiTests, SetupApiTestCase) :
	ROUTERS = ("analytics_router",)
	CALLS = [("GET", DIGEST, None), ("PUT", DIGEST, {"channel_id" : str(TEXT)})]
	FOREIGN = [("PUT", DIGEST, {"channel_id" : OTHER_TEXT})]

	def setUp(self) :
		super().setUp()
		self.addCleanup(Scheduler._queued.clear)

	def make_foreign(self) :
		self.ok("PUT", f"/analytics/{OTHER}/digest", {"channel_id" : OTHER_TEXT})

	def foreign_state(self) :
		self.assertIsNone(self.ok("GET", DIGEST)["channel_id"])
		return self.ok("GET", f"/analytics/{OTHER}/digest")

	def test_what_every_route_must_do(self) :
		self.check_all_routes()

	def test_the_digest(self) :
		answer = self.ok("PUT", DIGEST, {"channel_id" : str(TEXT)})
		self.assertEqual((answer["channel_id"], answer["timezone"], answer["public"]), (str(TEXT), "UTC", False))
		self.assertGreater(datetime.fromisoformat(answer["next"]), datetime.now(timezone.utc))
		self.assertEqual(self.ok("PUT", DIGEST, {"channel_id" : None})["next"], None)
		self.assertIsNone(Digest.channel_id(GUILD))
		self.refused("PUT", DIGEST, {})
		self.refused("PUT", DIGEST, {"channel_id" : FORUM}, status=404)
		self.guild.get_channel(TEXT).permissions_for = lambda who : discord.Permissions(view_channel=True)
		self.refused("PUT", DIGEST, {"channel_id" : TEXT}, says="to post the weekly digest")
		only_here("analytics.manage", TEXT)
		self.refused("PUT", DIGEST, {"channel_id" : TEXT}, user=MEMBER, says="I need these permissions in #channel201")
		only_here("analytics.manage", VOICE)
		self.refused("PUT", DIGEST, {"channel_id" : TEXT}, user=MEMBER, says="You can't set up the digest in #channel201")


class TestTheListOfRoutes(unittest.TestCase) :

	def test_every_route_is_in_the_docstring(self) :
		"""The docstring of api/__init__.py is what whoever builds the dashboard reads."""
		listed = set(re.findall(r"^\s*(GET|POST|PUT|DELETE)\s+(/\S*)", api.__doc__, re.MULTILINE))
		routes = {(method, re.sub(r"\{(\w+?)(?::\w+)?\}", r"{\1}", route.path)) for name in api.__all__
		          for route in getattr(api, name).routes for method in route.methods - {"HEAD"}}
		self.assertEqual(sorted(routes - listed), [], "missing in the list")
		self.assertEqual(sorted(listed - routes), [], "in the list, but not a route")


if __name__ == "__main__" :
	unittest.main()
