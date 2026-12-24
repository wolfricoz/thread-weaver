"""Tests for automod's filters (classes/automod/rules, overhaul item 03-5): each catches its cases and lets normal
messages through, and AFK messages and plain names go through the same rules. No message leaves the test."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from tests.test_modules.automod_helpers import AutomodTestCase, CHANNEL, ELSEWHERE, FORBIDDEN, GUILD, \
	OTHER_GUILD, ROLE, STAFF

from classes.automation.common import Refused
from classes.automod import Engine, Rules
from classes.automod.rules import counters, Invites, TYPES
from classes.automod.rules import text as texts
from data.enums.AutoMod import Action
from modules.Afk import AfkCommands
from views.automod.RuleForm import RuleForm
from views.automod.RulePanel import summary


def file(name="cat.png", size=10) :
	return SimpleNamespace(id=1, filename=name, size=size)


class FilterTestCase(AutomodTestCase) :

	async def catches(self, *texts) :
		for text in texts :
			with self.subTest(text) :
				self.assertTrue(await self.removes(text))

	async def allows(self, *texts) :
		for text in texts :
			with self.subTest(text) :
				self.assertFalse(await self.removes(text))


class TestEveryType(FilterTestCase) :

	async def test_what_staff_see(self) :
		"""Every type has its texts, within Discord's limits, and starts with settings it accepts."""
		for kind, rule in TYPES.items() :
			with self.subTest(kind) :
				self.assertTrue(rule.label and rule.help.endswith(".") and rule.says)
				self.assertEqual(rule.checks_text, bool(rule.refusal))
				self.assertLessEqual(len(rule.fields), 5)
				for field in rule.fields :
					self.assertLessEqual(len(field.label), 45)
					self.assertLessEqual(len(field.help), 100)
				form = RuleForm(kind, None)
				typed = {key : box.default or "" for key, box in form.inputs.items()}
				if kind == "words" :
					typed["words"] = "spam"
				row = Rules.add(GUILD, kind, Rules.read_settings(kind, typed))
				self.assertLess(len(summary(row, self.guild)), 2000)
		self.assertEqual(len(Rules.for_server(GUILD)), len(TYPES))

	async def test_a_normal_message_passes_every_rule(self) :
		for kind in set(TYPES) - {"words", "media_only", "flood"} :  # the flood would be this test
			self.add(kind)
		await self.allows("Hello! Does anyone know how to fix this?", "LOL ok", "Žluťoučký kůň", "Tiếng Việt", "สวัสดีครับ",
		                  "नमस्ते दुनिया", "👍🏽❤️", "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645")


class TestWords(FilterTestCase) :

	async def test_words(self) :
		self.add("words", words=["bad", "very ugly", "spam*", "*tion", "c++", "*ell*"])
		await self.catches("so BAD!", "bad", "a very\nugly thing", "spammers", "action", "I like C++ more", "hello", "b\u200bad",
		                   "𝓫𝓪𝓭", "bad_boy", "badge bad")
		await self.allows("badge", "forbad", "antispam", "actions", "very", "")

	async def test_regexes(self) :
		self.add("words", regexes=[r"fr[e3]{2}\s+stuff"])
		await self.catches("FR33  stuff")
		await self.allows("free of stuff")

	async def test_refused(self) :
		read = lambda words="", regexes="" : Rules.add(GUILD, "words", Rules.read_settings(
			"words", {"words" : words, "regexes" : regexes}))
		for wrong in ({}, {"words" : "*"}, {"words" : "a*b"}, {"words" : "x" * 101}, {"words" : "\u200b"}, {"regexes" : "(open"},
		              {"regexes" : "(?=ahead)x"}, {"words" : "\n".join(map(str, range(201)))}) :
			with self.subTest(wrong), self.assertRaises(Refused) :
				read(**wrong)
		self.assertIn('"bad", "ugly"', read(words=" bad \n\nugly\nbad").settings)

	async def test_too_many_regexes_on_a_server(self) :
		self.add("words", regexes=[f"number{i}" for i in range(Rules.MAX_REGEXES)])
		with self.assertRaisesRegex(Refused, "All rules together") :
			self.add("words", regexes=["another"])
		self.add("words", words=["another"])

	async def test_forwards_and_polls(self) :
		self.add("words", words=["bad"])
		self.assertTrue(await self.removes("", snapshots=[SimpleNamespace(content="bad", attachments=[])]))
		poll = SimpleNamespace(question="Which?", answers=[SimpleNamespace(text="good"), SimpleNamespace(text="bad")])
		self.assertTrue(await self.removes("", poll=poll))


class TestInvites(FilterTestCase) :

	def setUp(self) :
		super().setUp()
		patch.dict(Invites._known, clear=True).start()
		self.servers = {"ours" : GUILD, "friend" : 123456789012345678, "ad" : 999}
		self.bot = SimpleNamespace(fetch_invite=AsyncMock(side_effect=self.fetch))
		patch.object(Invites, "bot", self.bot).start()

	async def fetch(self, code, **options) :
		if code not in self.servers :
			raise discord.NotFound(SimpleNamespace(status=404, reason=""), "unknown")
		return SimpleNamespace(guild=SimpleNamespace(id=self.servers[code]))

	async def test_invites(self) :
		self.add("invites", servers=["123456789012345678", "discord.gg/listed"])
		await self.catches("join discord.gg/ad", "https://discord.com/invite/ad", "HTTPS://DISCORDAPP.COM/invite/ad", ".gg/ad",
		                   "discord.gg/gone", "disc\u200bord.gg/ad", "discord.gg/%61d", "discord.gg/ours discord.gg/ad")
		self.guild.vanity_url_code = "vanity"
		await self.allows("discord.gg/ours", "discord.gg/friend", "discord.gg/listed", "discord.gg/vanity", "op.gg/champions",
		                  "discord.gg is Discord's domain")

	async def test_each_invite_is_looked_up_once(self) :
		self.add("invites", Action.LOG)
		for _ in range(3) :
			await self.send(text="discord.gg/ad and discord.gg/ad")
		self.bot.fetch_invite.assert_awaited_once()
		await self.send(text="no invite")
		self.bot.fetch_invite.assert_awaited_once()

	async def test_many_invites_are_not_looked_up(self) :
		self.add("invites")
		await self.catches(" ".join(f"discord.gg/code{i}" for i in range(6)))
		self.bot.fetch_invite.assert_not_awaited()

	async def test_when_discord_cannot_be_asked(self) :
		self.add("invites")
		for error in (FORBIDDEN, TimeoutError(), OSError()) :
			self.bot.fetch_invite.side_effect = error
			await self.allows("discord.gg/ad")
		self.assertEqual(Invites._known, {}, "asked again next time")

	async def test_settings(self) :
		read = lambda typed : Rules.read_settings("invites", {"servers" : typed})["servers"]
		self.assertEqual(read(f"123456789012345678\nhttps://discord.gg/abc"), ["123456789012345678", "discord.gg/abc"])
		with self.assertRaises(Refused) :
			read("My friends")


class TestLinks(FilterTestCase) :

	async def test_every_link(self) :
		self.add("links")
		await self.catches("https://example.com", "see http://example.com/x?y=1", "[docs](https://example.com)",
		                   f"https://discord.com/channels/{OTHER_GUILD}/1/2", f"https://discord.com/channels/{GUILD}@evil.example")
		await self.allows("example.com", f"https://discord.com/channels/{GUILD}/1/2", "http is a protocol", "https://")

	async def test_blocked_domains(self) :
		self.add("links", blocked=["evil.example"])
		await self.catches("https://evil.example/x", "https://www.EVIL.example", "evil.example", "https://good.example@evil.example",
		                   "https:/\\evil.example", "https://evil.example:443", "[a](https://evil.example)b",
		                   "[a](https://evil.example)@good.example", "https://ｅvil.example", "https://evil。example",
		                   "https://%65vil.example")
		await self.allows("https://good.example", "https://notevil.example", "https://evil.example.org",
		                  "https://good.example/evil", "evil")

	async def test_allowed_domains(self) :
		self.add("links", allowed=["good.example"])
		await self.allows("https://good.example/a", "https://sub.good.example", "[a](https://good.example)")
		await self.catches("https://other.example", "https://good.example https://other.example", "https://good.example.evil.example")

	async def test_blocked_wins(self) :
		self.add("links", allowed=["good.example"], blocked=["bad.good.example"])
		await self.catches("https://bad.good.example")
		await self.allows("https://good.example")

	def test_domains(self) :
		for typed, stored in (("https://Example.com/x", "example.com"), ("*.example.com", "example.com"),
		                      ("münchen.example", "xn--mnchen-3ya.example")) :
			self.assertEqual(texts.domain_line(typed), stored)
		for wrong in ("example", "two words", "http://", "a..b") :
			with self.subTest(wrong), self.assertRaises(Refused) :
				texts.domain_line(wrong)


class TestMentions(FilterTestCase) :

	async def send_with(self, members=(), roles=(), everyone=False, text="hi") :
		message = self.message(text)
		message.raw_mentions, message.raw_role_mentions, message.mention_everyone = list(members), list(roles), everyone
		return (await self.send(message)).removed

	async def test_mentions(self) :
		self.add("mentions", most=3)
		self.assertTrue(await self.send_with([1, 2, 3], [4]))
		self.assertFalse(await self.send_with([1, 2], [4]))
		self.assertFalse(await self.send_with([1] * 9), "one member")

	async def test_everyone(self) :
		self.add("mentions")
		self.assertTrue(await self.send_with(text="hey @everyone"))
		self.assertTrue(await self.send_with(text="@here"))
		self.assertFalse(await self.send_with(text="@everyone", everyone=True), "they may")
		self.assertFalse(await self.send_with(text="type `@everyone` or me@heretic.example"))


class TestCounting(FilterTestCase) :

	def setUp(self) :
		super().setUp()
		self.now = 1000.0
		patch.object(counters, "monotonic", lambda : self.now).start()

	async def post(self, *texts, **options) :
		return [(await self.send(text=text, **options)).removed for text in texts]

	async def test_flood(self) :
		self.add("flood", Action.WARN, messages=3, seconds=5)
		first, second = self.message("a"), self.message("b", channel=self.elsewhere)
		self.assertFalse((await self.send(first)).removed or (await self.send(second)).removed)
		self.assertEqual(await self.post("c", "d"), [True, True])
		self.channel.delete_messages.assert_awaited_once()
		self.elsewhere.delete_messages.assert_awaited_once()
		self.assertEqual([m.id for m in self.channel.delete_messages.await_args.args[0]], [first.id])
		self.assertEqual(len(self.cases()), 1, "one flood, one punishment")
		self.now += 6
		self.assertEqual(await self.post("e", "f"), [False, False])

	async def test_only_logging_a_flood_deletes_nothing(self) :
		self.add("flood", Action.LOG, messages=3)
		self.assertEqual(await self.post("a", "b", "c"), [False] * 3)
		self.channel.delete_messages.assert_not_awaited()
		self.assertEqual(len(self.infractions()), 1)

	async def test_a_slow_or_shared_conversation_is_no_flood(self) :
		self.add("flood", messages=3, seconds=5)
		for _ in range(5) :
			self.assertEqual(await self.post("a"), [False])
			self.now += 3
		other = self.person(9)
		self.now += 9
		self.assertEqual(await self.post("a", "b") + await self.post("c", "d", author=other), [False] * 4)

	async def test_an_edit_is_not_another_message(self) :
		self.add("flood", messages=3)
		self.assertEqual(await self.post("a", "b") + await self.post("c", edited=True), [False] * 3)

	async def test_repeats(self) :
		self.add("repeats", times=3, seconds=60)
		self.assertEqual(await self.post("Buy  this", "other", "buy this", "BUY THIS"), [False, False, False, True])
		self.assertEqual(len(self.channel.delete_messages.await_args.args[0]), 2)
		self.now += 100
		self.assertEqual(await self.post("buy this"), [False])

	async def test_repeated_files_and_empty_messages(self) :
		self.add("repeats", times=2)
		self.assertEqual(await self.post("", "", ""), [False] * 3)
		self.assertEqual(await self.post("", attachments=[file()]) + await self.post("", attachments=[file("b.png")]), [False] * 2)
		self.assertEqual(await self.post("", attachments=[file()]), [True])

	def test_forgotten_after_the_window(self) :
		window = counters.Window(5)
		with patch.object(counters, "SWEEP_EVERY", 10) :
			for i in range(9) :
				window.add(i, self.message())
			self.now += 6
			window.add("new", self.message())
		self.assertEqual(len(window), 1)


class TestLooks(FilterTestCase) :

	async def test_caps(self) :
		self.add("caps")
		await self.catches("STOP SHOUTING AT ME", "THIS IS mostly LOUD TEXT")
		await self.allows("OK THEN", "Normal Text With Capitals", "<:SHOUTINGEMOJI:123> hi", "https://example.com/ABCDEFGHIJKLMNOP",
		                  "你好你好你好你好你好你好", "1234567890 !!!!")

	async def test_emoji(self) :
		self.add("emoji", most=3)
		await self.catches("😀😀😀😀", "<:a:1><a:b:2>😀🇳🇱", "1️⃣2️⃣3️⃣4️⃣")
		await self.allows("😀😀😀", "👨‍👩‍👧‍👦👍🏽🏴󠁧󠁢󠁥󠁮󠁧󠁿", "1 2 3 4 #5", "text → text • text")

	async def test_zalgo_and_invisible(self) :
		self.add("zalgo")
		await self.catches("h\u0300\u0301\u0302\u0303\u0304i", "\u200b", "\u3164\u3164", "hi" + "\u200b" * 11, "x" + "\U000e0041" * 11)
		await self.allows("café", "e\u0301", "a\u200bb", "🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f" * 3, "❤️")
		self.assertFalse(await self.removes("", attachments=[file()]))


class TestFilesAndChannels(FilterTestCase) :

	async def files(self, *names) :
		return await self.removes("", attachments=[file(name) for name in names])

	async def test_blocked_types(self) :
		self.add("attachments")
		for names, removed in ((["cat.png"], False), (["cat.png", "Setup.EXE"], True), (["cat.png.scr"], True), (["x.exe. "], True),
		                       (["exe"], False), ([], False)) :
			self.assertEqual(await self.files(*names), removed, names)

	async def test_allowed_types_and_every_file(self) :
		rule = self.add("attachments", allowed=["png"])
		self.assertEqual([await self.files(name) for name in ("a.png", "a.jpg", "noname")], [False, True, True])
		Rules.change(GUILD, rule.id, settings={"allowed" : [], "blocked" : []})
		self.assertEqual([await self.files("a.png"), await self.files()], [True, False])
		self.assertEqual(Rules.read_settings("attachments", {"allowed" : ".PNG\n*.jpg"})["allowed"], ["png", "jpg"])

	async def test_media_only(self) :
		row = self.add("media_only")
		self.assertFalse(await self.removes("text"), "no channels chosen yet")
		Rules.change(GUILD, row.id, channels=[CHANNEL])
		self.assertTrue(await self.removes("text"))
		for options in ({"attachments" : [file()]}, {"text" : "look https://example.com/cat"}, {"channel" : self.elsewhere}) :
			self.assertFalse(await self.removes(**options), options)
		thread = self.make_channel(70, discord.Thread, parent_id=CHANNEL, parent=self.channel)
		self.assertFalse(await self.removes("text", channel=thread))
		self.assertTrue(await self.removes("text", channel=thread, message_id=70, edited=True), "what starts a forum post")

	async def test_text_only(self) :
		self.add("text_only", channels=[CHANNEL])
		self.assertTrue(await self.removes("", attachments=[file()]))
		self.assertTrue(await self.removes("https://tenor.com/view/1"))
		sticker = self.message("")
		sticker.stickers = [SimpleNamespace(id=1)]
		self.assertTrue((await self.send(sticker)).removed)
		await self.allows("text", "https://example.com")


class TestTexts(FilterTestCase) :
	"""AFK messages and names, which the bot shows for a member."""

	async def test_text_problem(self) :
		self.add("words", words=["bad"], roles=[ROLE])
		self.add("words", Action.LOG, words=["watched"])
		self.add("links", channels=[ELSEWHERE])
		problem = lambda text, member=self.member : Engine.text_problem(member, text)
		self.assertIn("word", await problem("back at bad o'clock"))
		self.assertIn("link", await problem("https://example.com"))
		for fine in ("", "lunch", "watched") :
			self.assertIsNone(await problem(fine))
		self.assertIsNone(await problem("bad", self.person(9, roles=[ROLE])))
		self.assertIsNone(await problem("bad", self.person(STAFF, manage_messages=True)))
		self.assertEqual(self.infractions(), [], "refused, not an infraction")
		self.config["MODULE_AUTOMOD"] = "DISABLED"
		self.assertIsNone(await problem("bad"))

	async def test_an_invite_in_a_text(self) :
		self.add("invites")
		bot = SimpleNamespace(fetch_invite=AsyncMock(return_value=SimpleNamespace(guild=SimpleNamespace(id=5))))
		with patch.object(Invites, "bot", bot), patch.dict(Invites._known, clear=True) :
			self.assertIn("invite", await Engine.text_problem(self.member, "discord.gg/ad"))

	async def test_word_problem(self) :
		self.assertIsNone(Engine.word_problem(GUILD, "bad"))
		self.add("words", words=["bad*"], roles=[ROLE])
		self.add("links")
		self.assertIn("word", Engine.word_problem(GUILD, "Badge"))
		self.assertIsNone(Engine.word_problem(GUILD, "Good https://example.com"))
		self.assertIsNone(Engine.word_problem(OTHER_GUILD, "Badge"))

	async def test_afk(self) :
		self.add("words", words=["bad"])
		with patch("modules.Afk.Afk.set_away") as away, patch("modules.Afk.send_response", AsyncMock()) as answer :
			interaction = MagicMock(user=self.member)
			await AfkCommands.afk.callback(AfkCommands(None), interaction, "bad day")
			away.assert_not_called()
			self.assertIn("not AFK yet", answer.await_args.args[1])
			self.assertTrue(answer.await_args.kwargs["ephemeral"])
			await AfkCommands.afk.callback(AfkCommands(None), interaction, "good day")
			away.assert_called_once()


if __name__ == "__main__" :
	unittest.main()
