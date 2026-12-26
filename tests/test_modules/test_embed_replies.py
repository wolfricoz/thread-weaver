"""Tests for classes/kernel/EmbedReplies.py: everything the bot says is in an embed.

install() isn't called here, because it changes discord.py for every other test. The wrappers are put around stand-ins."""
import inspect
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from discord.utils import MISSING

from classes.kernel import EmbedReplies
from classes.kernel.EmbedReplies import Preview, convert, embed_of, pings, split, text_of

ROOT = Path(__file__).resolve().parents[2]
NOBODY = discord.AllowedMentions.none()


def sent(content, **options) :
	"""What convert() makes of a new message: the text above the embeds, and the embeds' texts."""
	above, changed = convert(content, options)
	return above, [embed.description for embed in changed.get("embeds", [])]


def message(content="", *embeds, bot=True) :
	return SimpleNamespace(content=content, embeds=list(embeds), author=SimpleNamespace(bot=bot))


def http_error(code: int, status: int = 403) -> discord.HTTPException :
	return discord.HTTPException(SimpleNamespace(status=status, reason="no"), {"code" : code, "message" : "no"})


class TestNewMessages(unittest.TestCase) :

	def test_text_goes_in_an_embed(self) :
		self.assertEqual((None, ["Saved."]), sent("Saved."))

	def test_no_text_stays_as_it_is(self) :
		embed = discord.Embed(title="Card")
		for content in (None, MISSING, " ", "") :
			options = {"embed" : embed}
			self.assertEqual((content, options), convert(content, options))

	def test_text_comes_above_the_embed_that_was_there(self) :
		card = discord.Embed(description="Card")
		self.assertEqual((None, ["Text", "Card"]), sent("Text", embed=card))
		self.assertEqual((None, ["Text", "Card"]), sent("Text", embeds=[card]))
		self.assertNotIn("embed", convert("Text", {"embed" : card})[1])

	def test_embed_none_or_missing_is_no_embed(self) :
		self.assertEqual((None, ["Text"]), sent("Text", embed=None))
		self.assertEqual((None, ["Text"]), sent("Text", embed=MISSING))

	def test_the_first_emoji_decides_the_colour(self) :
		for text, colour in (("❌ No", EmbedReplies.ERROR), ("⚠️ Careful", EmbedReplies.WARNING),
		                     ("✅ Done", EmbedReplies.SUCCESS), ("Hello ❌", EmbedReplies.DEFAULT)) :
			self.assertEqual(colour, embed_of(text).colour, text)

	def test_other_options_stay(self) :
		view = object()
		_, options = convert("Text", {"view" : view, "ephemeral" : True, "allowed_mentions" : NOBODY})
		self.assertIs(view, options["view"])
		self.assertTrue(options["ephemeral"])
		self.assertIs(NOBODY, options["allowed_mentions"])

	def test_suppressed_previews_dont_hide_the_embed(self) :
		self.assertNotIn("suppress_embeds", convert("Text", {"suppress_embeds" : True})[1])

	def test_links_that_need_a_preview_stay_text(self) :
		for text in ("https://example.com/cat.gif", Preview("New video: https://example.com/v")) :
			self.assertEqual((text, []), sent(text))
		self.assertEqual((None, ["Posted: https://example.com"]), sent("Posted: https://example.com"))

	def test_too_much_for_one_message_stays_text(self) :
		form = discord.Embed(description="a" * 4000)
		form.add_field(name="b", value="c" * 1000)
		self.assertEqual("t" * 1500, convert("t" * 1500, {"embed" : form})[0])
		cards = [discord.Embed(title="x")] * 10
		self.assertEqual("Text", convert("Text", {"embeds" : cards})[0])

	def test_discord_accepts_the_result(self) :
		content, options = convert("<@1> hi", {"embed" : discord.Embed(title="Card")})
		with discord.http.handle_message_parameters(content, **options) as made :
			self.assertEqual("<@1>", made.payload["content"])
			self.assertEqual(["<@1> hi", None], [embed.get("description") for embed in made.payload["embeds"]])


class TestPings(unittest.TestCase) :

	def test_only_what_may_ping_is_repeated(self) :
		text = "<@1> <@!2> <@&3> @everyone <@1>"
		some = discord.AllowedMentions(everyone=False, users=[discord.Object(1)], roles=[discord.Object(3)])
		self.assertEqual("<@1> <@&3>", pings(text, some))
		self.assertEqual("", pings(text, NOBODY))
		self.assertEqual("<@1> <@!2> <@&3> @everyone", pings(text, None))
		self.assertEqual("<@1> <@!2>", pings(text, discord.AllowedMentions(everyone=False, roles=False, users=True)))

	def test_code_pings_nobody(self) :
		self.assertEqual("", pings("`@everyone` ```\n<@1>\n```", None))

	def test_a_ticket_still_pings_its_member_and_staff(self) :
		mentions = discord.AllowedMentions(everyone=False, users=[discord.Object(1)], roles=[discord.Object(3)])
		self.assertEqual(("<@1> <@&3>", ["Hi"]), sent("<@1> <@&3>\nHi", allowed_mentions=mentions))

	def test_a_first_line_of_pings_isnt_repeated(self) :
		content, options = convert("<@1> <@&3>\nHi <@1>, thanks.", {})
		self.assertEqual(("<@1> <@&3>", "Hi <@1>, thanks."), (content, options["embeds"][0].description))
		for text, allowed in (("<@1> <@&3>\nHi", NOBODY), ("<@1>, hi\nBye", None)) :
			_, options = convert(text, {"allowed_mentions" : allowed})
			self.assertEqual(text, options["embeds"][0].description)

	def test_a_private_answer_pings_nobody(self) :
		self.assertIsNone(convert("Warned <@1>", {}, private=True)[0])

	def test_only_a_mention_stays_text(self) :
		card = discord.Embed(title="Card")
		self.assertEqual(("<@&3>", {"embed" : card}), convert("<@&3>", {"embed" : card}))


class TestEdits(unittest.TestCase) :

	def test_new_text_replaces_the_old(self) :
		content, options = convert("Done <@1>", {"view" : None}, new=False)
		self.assertIsNone(content)
		self.assertEqual(["Done <@1>"], [embed.description for embed in options["embeds"]])

	def test_without_content_nothing_changes(self) :
		options = {"view" : None}
		self.assertEqual((MISSING, options), convert(MISSING, options, new=False))

	def test_text_that_stays_text_removes_the_old_embed(self) :
		for text in (" ", None, "https://example.com") :
			self.assertEqual((text, {"embeds" : []}), convert(text, {}, new=False))
		self.assertEqual(("Text", {"embeds" : []}), convert("Text", {}, new=False, can_embed=False))

	def test_an_embed_that_is_passed_along_stays(self) :
		card = discord.Embed(title="Card")
		self.assertEqual((None, {"embed" : card}), convert(None, {"embed" : card}, new=False))
		self.assertEqual(card, convert("Text", {"embed" : card}, new=False)[1]["embeds"][1])


class TestReadingBack(unittest.TestCase) :

	def test_a_sent_text_is_read_back(self) :
		card = discord.Embed(title="Answers", description="Card")
		above, options = convert("<@1> hi", {"embed" : card})
		self.assertEqual(("<@1> hi", [card]), split(message(above, *options["embeds"])))

	def test_old_messages_and_members_are_read_as_they_are(self) :
		self.assertEqual("Old", text_of(message("Old")))
		link = embed_of("A preview")
		self.assertEqual(("Look", [link]), split(message("Look", link, bot=False)))

	def test_other_embeds_are_no_text(self) :
		relayed = discord.Embed(description="Hi", colour=discord.Colour.green())
		relayed.set_author(name="Member: bob")
		plain = discord.Embed(description="Hi")
		for embed in (relayed, plain) :
			self.assertEqual(("", [embed]), split(message("", embed)))


class TestWrappers(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		self.sender = AsyncMock(__name__="send", __doc__="", return_value="message")

	def test_every_method_exists_with_the_options_used(self) :
		for owner, name, _ in EmbedReplies.METHODS :
			options = inspect.signature(getattr(owner, name)).parameters
			self.assertLessEqual({"content", "embed", "embeds", "view", "allowed_mentions"}, set(options), f"{owner}.{name}")

	def test_the_bot_installs_it(self) :
		self.assertRegex((ROOT / "main.py").read_text(encoding="utf-8"), r"(?m)^EmbedReplies\.install\(\)$")

	def test_no_code_reads_the_bots_text_from_its_content(self) :
		"""interaction.message is always the bot's own."""
		for folder in ("classes", "modules", "views", "listeners") :
			for file in (ROOT / folder).rglob("*.py") :
				self.assertIsNone(re.search(r"interaction\.message\.content", file.read_text(encoding="utf-8")), file)

	def channel(self, embed_links: bool) :
		channel = MagicMock(spec=discord.TextChannel)
		channel.permissions_for.return_value = discord.Permissions(embed_links=embed_links)
		return channel

	async def test_a_channel_without_embed_links_gets_text(self) :
		send = EmbedReplies._wrapped_send(self.sender)
		for allowed in (True, False) :
			await send(self.channel(allowed), "Text")
			self.assertEqual("embeds" in self.sender.await_args.kwargs, allowed)
			self.assertEqual(self.sender.await_args.args[1], None if allowed else "Text")

	async def test_layouts_are_left_alone(self) :
		options = {"view" : discord.ui.LayoutView()}
		self.assertEqual(("x", options), convert("x", options))

	async def test_a_person_gets_an_embed(self) :
		self.assertEqual("message", await EmbedReplies._wrapped_send(self.sender)(MagicMock(spec=discord.Member), "Text"))
		self.assertEqual("Text", self.sender.await_args.kwargs["embeds"][0].description)

	async def test_an_answer_looks_at_the_apps_permissions(self) :
		send = EmbedReplies._wrapped_response(self.sender)
		for guild_id, allowed, embeds in ((1, True, True), (1, False, False), (None, False, True)) :
			parent = SimpleNamespace(guild_id=guild_id, app_permissions=discord.Permissions(embed_links=allowed))
			await send(SimpleNamespace(_parent=parent), "Text", ephemeral=True)
			self.assertEqual(embeds, "embeds" in self.sender.await_args.kwargs)

	async def test_a_refused_followup_is_sent_as_text(self) :
		for code in (50006, 50013) :
			self.sender.side_effect = [http_error(code), "message"]
			self.assertEqual("message", await EmbedReplies._wrapped_followup(self.sender)(None, "Text", ephemeral=True))
			self.assertEqual("Text", self.sender.await_args.args[1])
			self.assertEqual({"ephemeral" : True}, self.sender.await_args.kwargs)

	async def test_other_errors_of_a_followup_are_raised(self) :
		for error, options in ((http_error(10015, 404), {}), (http_error(50013), {"file" : "a file"})) :
			self.sender.side_effect = [error]
			with self.assertRaises(discord.HTTPException) :
				await EmbedReplies._wrapped_followup(self.sender)(None, "Text", **options)


if __name__ == "__main__" :
	unittest.main()
