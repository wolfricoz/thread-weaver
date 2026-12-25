"""Tests for the pages in docs/ that are written by hand (overhaul item 99-8): links, old pages, modules and premium."""
import importlib
import inspect
import os
import posixpath
import re
import unittest
from glob import glob

from discord import app_commands
from discord.ext import commands

from database.database import create_bot_database

# Importing the cogs runs AccessControl() through their premium checks, which reads the staff table.
create_bot_database()

from classes.automation import Autoresponders  # noqa: E402
from classes.discordcontrollers.forum import KeepAlive  # noqa: E402
from classes.feeds import Poller  # noqa: E402
from classes.kernel import Modules  # noqa: E402
from classes.utility import LockSchedules, Sticky  # noqa: E402
from resources.configs.Limits import FREE_BLACKLIST_WORD_LIMIT  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DOCS = os.path.join(ROOT, "docs")
LINK = re.compile(r"\]\(([^)\s]+)\)|href=\"([^\"]+)\"")
# The pages from before the overhaul. People have links to them, so a page that moves leaves one that forwards.
OLD_PAGES = ["commands.md", "config.md", "index.md", "privacypolicy.md",
             *(f"commands/{name}.md" for name in ("CleanUp", "Config", "Dev", "Export", "Forums", "General", "Support"))]


def read(page: str) -> str :
	with open(os.path.join(DOCS, page), encoding="utf-8") as file :
		return file.read()


def pages() -> list[str] :
	return [os.path.relpath(path, DOCS).replace("\\", "/") for path in glob(os.path.join(DOCS, "**", "*.md"), recursive=True)]


def exists(page: str) -> bool :
	return os.path.isfile(os.path.join(DOCS, page))


def premium_commands() -> set[str] :
	"""Every command with AccessControl().check_premium(), by its full name."""
	names = set()
	for path in glob(os.path.join(ROOT, "modules", "*.py")) :
		module = importlib.import_module(f"modules.{os.path.basename(path)[:-3]}")
		for cog in vars(module).values() :
			if not (inspect.isclass(cog) and issubclass(cog, commands.GroupCog) and cog.__module__ == module.__name__) :
				continue
			names |= {f"/{cog.__cog_group_name__} {member.name}" for member in vars(cog).values()
			          if isinstance(member, app_commands.Command)
			          and any("check_premium" in check.__qualname__ for check in member.checks)}
	return names


class TestPages(unittest.TestCase) :

	def test_every_link_goes_to_a_page_that_exists(self) :
		found = 0
		for page in pages() :
			for match in LINK.finditer(read(page)) :
				target = (match[1] or match[2]).split("#")[0]
				if not target or re.match(r"[a-z]+:", target) :
					continue
				found += 1
				path = posixpath.normpath(posixpath.join(posixpath.dirname(page), target))
				self.assertTrue(exists(path), f"{page} links to {target}")
		self.assertGreater(found, 30)

	def test_links_from_the_bot_to_the_docs(self) :
		for path in glob(os.path.join(ROOT, "classes", "**", "*.py"), recursive=True) + \
				glob(os.path.join(ROOT, "views", "**", "*.py"), recursive=True) :
			with open(path, encoding="utf-8") as file :
				for page in re.findall(r"\{DOCS_URL\}([\w/]+)\.html", file.read()) :
					self.assertTrue(exists(f"{page}.md"), f"{path} links to {page}")

	def test_pages_from_before_the_overhaul_are_still_there(self) :
		for page in OLD_PAGES :
			self.assertTrue(exists(page), f"{page} moved: leave a page there that forwards to the new one")

	def test_every_module_is_in_the_overview(self) :
		headings = re.findall(r"^## (.+)$", read("modules.md"), re.MULTILINE)
		self.assertEqual({module.label for module in Modules.REGISTRY.values()} - set(headings), set(), "add it to docs/modules.md")


class TestPremium(unittest.TestCase) :

	@classmethod
	def setUpClass(cls) :
		create_bot_database()  # these import cogs, and another module may have dropped the tables since the import above

	def test_every_premium_command_is_listed(self) :
		page, names = read("premium.md"), premium_commands()
		self.assertIn("/forum sla", names)
		self.assertEqual({name for name in names if f"`{name}`" not in page}, set(), "add it to docs/premium.md")

	def test_the_limits_are_the_ones_in_the_code(self) :
		rows = {row.split("|")[1].strip() : [cell.strip() for cell in row.split("|")[2 :4]]
		        for row in read("premium.md").splitlines() if row.startswith("| ")}
		minutes = [f"Every {int(every.total_seconds() // 60)} minutes" for every in (Poller.FREE_EVERY, Poller.PREMIUM_EVERY)]
		for what, expected in (
				("Threads kept open (`/keepalive`)", [str(KeepAlive.FREE_LIMIT)]),
				("Blocked words per forum (`/forum blacklist_word`)", [str(FREE_BLACKLIST_WORD_LIMIT)]),
				("Autoresponders (`/autoresponder`)", [str(Autoresponders.FREE_LIMIT)]),
				("Sticky messages (`/sticky`)", [str(Sticky.FREE_LIMIT)]),
				("Scheduled locks (`/schedule lock`)", [str(LockSchedules.FREE_LIMIT)]),
				("Feeds (`/feed`)", [str(Poller.FREE_FEEDS), str(Poller.PREMIUM_FEEDS)]),
				("How often feeds are checked", minutes)) :
			self.assertEqual(rows[what][: len(expected)], expected, what)
		self.assertIn(f"stops at {KeepAlive.SERVER_LIMIT}", read("premium.md"))


if __name__ == "__main__" :
	unittest.main()
