"""Every user-facing mention of the bot reads project.data.BOT_NAME, so the rename is one line.

The scan looks at string literals in the bot's code (f-string parts included). It skips docstrings and
comments, which are prose for developers, and modules/Support.py, which is shared word-for-word with the
sister bots and already reads BOT_NAME.
"""
import ast
import os
import subprocess
import unittest

from project.data import BOT_NAME

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NAMES = ("banwatch", "ban watch", "ageverifier", "forum manager", "community weaver",
         "thread weaver")
SKIPPED = {"project/data.py", "modules/Support.py"}
# Member standing asks Banwatch for a ban count, so these mean the other bot. Only that name, and only here.
MEANS_BANWATCH = {"api/standing.py", "classes/banwatch.py", "classes/gdpr/Pending.py",
                  "classes/standing/Levels.py", "classes/standing/Setup.py", "modules/Standing.py",
                  "resources/configs/ConfigMapping.py", "views/moderation/StandingBlock.py"}


def docstring_nodes(tree) :
	nodes = set()
	for node in ast.walk(tree) :
		if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body :
			first = node.body[0]
			if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) :
				nodes.add(id(first.value))
	return nodes


def bot_sources() :
	listed = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True)
	for path in listed.stdout.split() :
		if path.startswith(("tests/", "alembic/")) or path in SKIPPED :
			continue
		yield path


class TestBotName(unittest.TestCase) :

	def test_no_hard_coded_bot_names(self) :
		found = []
		for path in bot_sources() :
			with open(os.path.join(ROOT, path), encoding="utf-8") as file :
				tree = ast.parse(file.read())
			skip = docstring_nodes(tree)
			for node in ast.walk(tree) :
				if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip :
					text = node.value.lower()
					if "github.io/" in text :
						continue  # repository URLs, not names
					found += [f"{path}:{node.lineno}: {name}" for name in NAMES
					          if name in text and not (name == "banwatch" and path in MEANS_BANWATCH)]
		self.assertEqual(found, [], "use project.data.BOT_NAME instead")

	def test_codename_is_not_the_public_name(self) :
		self.assertNotEqual(BOT_NAME.lower(), "thread weaver")


if __name__ == "__main__" :
	unittest.main()
