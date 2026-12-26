"""Tests that the generated docs match the commands (docsGenerator.py, /help, overhaul item 02-11).

After adding or renaming a command, run `python docsGenerator.py`. It imports the cogs, which read the database.
"""
import importlib
import inspect
import json
import os
import re
import unittest
from glob import glob
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands
from discord.ext import commands

from database.database import create_bot_database, drop_bot_database

# Importing the cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.automation.context import MESSAGE_PLACEHOLDERS  # noqa: E402
from classes.boosts import ThankYou  # noqa: E402
from project.data import CACHE  # noqa: E402
from resources.configs.ConfigMapping import (  # noqa: E402
	automod_settings,
	analytics_settings,
	boost_settings,
	ticket_settings,
	case_settings,
	channel_lists,
	channels,
	docs,
	engagement_settings,
	log_channels,
	log_ignore_lists,
	network_settings,
	roles,
	safety_settings,
	server_settings,
	staffmode_settings,
	toggles,
)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def read(*path) :
	with open(os.path.join(ROOT, *path), encoding="utf-8") as file :
		return file.read()


def command_names() -> set[str] :
	"""Every slash command in modules/, by its full name."""
	names = set()
	for path in glob(os.path.join(ROOT, "modules", "*.py")) :
		module = importlib.import_module(f"modules.{os.path.basename(path)[:-3]}")
		for cog in vars(module).values() :
			if not (inspect.isclass(cog) and issubclass(cog, commands.Cog) and cog.__module__ == module.__name__) :
				continue
			prefix = f"{cog.__cog_group_name__} " if issubclass(cog, commands.GroupCog) else ""
			for member in cog.__dict__.values() :
				if isinstance(member, app_commands.Group) :
					names |= {f"/{prefix}{member.name} {command.name}" for command in member.commands}
				elif isinstance(member, app_commands.Command) and member.parent is None :
					if not (inspect.getdoc(member.callback) or "").startswith(("skip", "[skip]")) :
						names.add(f"/{prefix}{member.name}")
	return names


class TestDocs(unittest.TestCase) :

	@classmethod
	def setUpClass(cls) :
		create_bot_database()
		cls.names = command_names()
		cls.cache = json.loads(read(*CACHE.split("/")))

	@classmethod
	def tearDownClass(cls) :
		drop_bot_database()

	def test_every_command_is_in_the_help_and_the_docs(self) :
		self.assertIn("/forum tagrule require", self.names)
		self.assertNotIn("/forum require", self.names)
		pages = "".join(read("docs", "commands", os.path.basename(p)) for p in glob(os.path.join(ROOT, "docs/commands/*.md")))
		self.assertEqual(self.names - set(self.cache), set(), "run docsGenerator.py")
		self.assertEqual({n for n in self.names if f"**Usage:** `{n}" not in pages}, set(), "run docsGenerator.py")
		self.assertNotIn("Missing Documentation", pages)

	def test_no_command_that_is_gone(self) :
		# modules/Support.py isn't in the repository yet, but its docs are.
		self.assertEqual({n for n in set(self.cache) - self.names if not n.startswith("/support ")}, set())

	def test_every_setting_is_documented(self) :
		page = read("docs", "config.md")
		for key in channels + toggles + roles + channel_lists + log_channels + log_ignore_lists + server_settings + case_settings \
				+ boost_settings + ticket_settings \
				+ safety_settings \
				+ staffmode_settings \
				+ automod_settings \
				+ engagement_settings \
				+ boost_settings \
				+ analytics_settings \
				+ network_settings :
			self.assertIn(f"### {key}\n", page)
			self.assertIn(key, docs)

	def test_every_placeholder_is_documented(self) :
		page = read("docs", "placeholders.md")
		for name, text in (MESSAGE_PLACEHOLDERS | ThankYou.PLACEHOLDERS).items() :
			self.assertIn(f"| `{{{name}}}` | {text} |", page)


	def test_every_module_has_a_guide_with_its_video(self) :
		overview, modules = read("docs", "guides.md"), read("docs", "modules.md")
		names = [name.lower() for name in re.findall(r"^## (.+)$", modules, re.MULTILINE)]
		self.assertEqual(sorted(names), sorted(os.path.basename(p)[:-3] for p in glob(os.path.join(ROOT, "docs/guides/*.md"))))
		for name in names :
			self.assertIn(f"](../videos/{name}.gif)", read("docs", "guides", f"{name}.md"))
			for page in (overview, modules) :
				self.assertIn(f"(guides/{name}.md)", page)

	def test_guides_only_name_commands_that_exist(self) :
		groups = {" ".join(name.split()[:n]) for name in self.names for n in (1, 2, 3)}
		for path in glob(os.path.join(ROOT, "docs/guides/*.md")) :
			with open(path, encoding="utf-8") as file :
				named = set(re.findall(r"`(/[a-z_ ]+)`", file.read()))
			self.assertEqual(named - groups, set(), os.path.basename(path))

	def test_links_between_pages_work(self) :
		for path in glob(os.path.join(ROOT, "docs/**/*.md"), recursive=True) :
			with open(path, encoding="utf-8") as file :
				links = re.findall(r"\]\(([^)#\s]+)", file.read())
			for link in links :
				if "://" not in link and not link.startswith("mailto:") :
					self.assertTrue(os.path.exists(os.path.join(os.path.dirname(path), link)), f"{os.path.basename(path)}: {link}")


class TestHelp(unittest.IsolatedAsyncioTestCase) :

	async def test_help_fits_discords_limits(self) :
		from views.v2.HelpLayout import HelpLayout
		with patch("views.v2.HelpLayout.ServerTransactions") as servers, patch.dict(os.environ) :
			os.environ.pop("DASHBOARD_URL", None)
			os.environ.pop("GUILD", None)
			servers.return_value.get.return_value = None
			layout = HelpLayout()
		self.assertLess(layout.content_length(), 4000)
		self.assertLess(max(len(name) + len(text) for name, text in layout.command_docs.items()), 3900)
		seen = set()
		for layout.current_page in range(layout.total_pages) :
			layout._update_page()
			for row in (c for c in layout.to_components() if c["type"] == discord.ComponentType.action_row.value) :
				self.assertTrue(row["components"], "Discord refuses an empty row")
			options = layout.selectrow.children[0].options
			self.assertLessEqual(len(options), 25)
			seen |= {option.label for option in options}
			self.assertTrue(all(len(o.label) <= 100 and 1 <= len(o.description) <= 100 for o in options))
		self.assertEqual(seen, set(layout.command_docs), "every command can be picked")

	async def test_picking_a_command_shows_its_text(self) :
		from views.v2.HelpLayout import HelpLayout
		with patch("views.v2.HelpLayout.ServerTransactions") as servers :
			servers.return_value.get.return_value = None
			layout = HelpLayout()
		select = layout.selectrow.children[0]
		name = select.options[0].label
		inter = MagicMock()
		inter.response.edit_message = AsyncMock()
		with patch.object(type(select), "values", [name]) :
			await select.callback(inter)
		self.assertTrue(layout.container.children[0].content.startswith(f"## {name}\n"))


if __name__ == "__main__" :
	unittest.main()
