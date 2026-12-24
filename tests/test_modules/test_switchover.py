"""Tests for what update.sh runs: scripts/switchover.py (runbook item 99-4) and scripts/backup.py (99-5).

The switch-over runs on the test database. pg_dump is replaced, so no PostgreSQL client is needed.
"""
import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from classes.kernel import Modules
from classes.kernel.Modules import Module
from database.database import Config, Servers, SessionLocal, create_bot_database
from scripts import backup, switchover

PLAIN, LOGS, CHOSE_OFF, LATER = 9_901, 9_902, 9_903, 9_904
OURS = (PLAIN, LOGS, CHOSE_OFF, LATER)
ALL_THREE = {name : Module(name, name.title(), "") for name in ("FORUMS", "AUTOMOD", "LOGGING")}


def add_server(server: int, **config: str) -> None :
	with SessionLocal() as session :
		session.add(Servers(id=server, owner="", name="", member_count=1))
		session.flush()
		session.add_all(Config(guild=server, key=key, value=value) for key, value in config.items())
		session.commit()


def modules_of(server: int) -> dict[str, str] :
	with SessionLocal() as session :
		rows = session.execute(select(Config.key, Config.value).where(Config.guild == server, Config.key.like("MODULE\\_%")))
		found = [(key.removeprefix("MODULE_"), value) for key, value in rows]
	assert len(found) == len(dict(found)), "a key was added twice"
	return dict(found)


class TestSwitchover(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.clear()
		self.addCleanup(self.clear)
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.file = Path(folder.name) / "done"
		add_server(PLAIN)
		add_server(LOGS, AUTOMOD_LOG="5")
		add_server(CHOSE_OFF, MODULE_FORUMS="DISABLED", CHANGES_LOG="5")

	def clear(self) :
		with SessionLocal() as session :
			session.execute(delete(Config).where(Config.guild.in_(OURS)))
			session.execute(delete(Servers).where(Servers.id.in_(OURS)))
			session.commit()

	def run_it(self, *arguments, modules=ALL_THREE) -> tuple[int, str] :
		said = io.StringIO()
		with patch.object(Modules, "REGISTRY", modules), contextlib.redirect_stdout(said) :
			return switchover.main(list(arguments), self.file), said.getvalue()

	def test_shows_only_without_apply(self) :
		code, said = self.run_it()
		self.assertEqual(code, 0)
		self.assertIn(str(PLAIN), said)
		self.assertEqual([modules_of(server) for server in (PLAIN, LOGS)], [{}, {}])
		self.assertFalse(self.file.exists())

	def test_switches_on_what_servers_use(self) :
		self.assertEqual(self.run_it("--apply")[0], 0)
		self.assertEqual(modules_of(PLAIN), {"FORUMS" : "ENABLED", "AUTOMOD" : "ENABLED"})
		self.assertEqual(modules_of(LOGS), dict.fromkeys(ALL_THREE, "ENABLED"))
		self.assertEqual(modules_of(CHOSE_OFF), {"FORUMS" : "DISABLED", "LOGGING" : "ENABLED"}, "its choice stays")

	def test_done_once(self) :
		self.run_it("--apply")
		add_server(LATER, AUTOMOD_LOG="5")
		code, said = self.run_it("--apply")
		self.assertEqual((code, modules_of(LATER)), (0, {}), "a server that joined later starts with everything off")
		self.assertIn("Nothing to switch on", said)
		self.file.unlink()
		before = [modules_of(server) for server in (PLAIN, LOGS, CHOSE_OFF)]
		self.run_it("--apply")
		self.assertEqual([modules_of(server) for server in (PLAIN, LOGS, CHOSE_OFF)], before, "again changes nothing")

	def test_a_module_that_comes_in_a_later_update(self) :
		self.run_it("--apply", modules={"FORUMS" : ALL_THREE["FORUMS"]})
		self.assertEqual(modules_of(LOGS), {"FORUMS" : "ENABLED"})
		add_server(LATER)
		self.run_it("--apply")
		self.assertEqual(modules_of(LOGS), dict.fromkeys(ALL_THREE, "ENABLED"))
		self.assertEqual(modules_of(LATER), {}, "Forums is off there, so Automod stays off too")

	def test_a_failure_changes_nothing_and_is_not_noted(self) :
		with patch("sqlalchemy.orm.Session.commit", side_effect=OperationalError("x", {}, Exception())) :
			code, said = self.run_it("--apply")
		self.assertEqual((code, modules_of(PLAIN), self.file.exists()), (1, {}, False))
		self.assertIn("Nothing was changed", said)

	def test_the_real_registry_has_forums(self) :
		self.assertIn("FORUMS", Modules.REGISTRY)


class TestBackup(unittest.TestCase) :

	def setUp(self) :
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.folder = Path(folder.name) / "backups"

	def make(self, content: bytes = b"data", fails: Exception | None = None) :
		def pg_dump(command, env, check) :
			self.command, self.env = command, env
			Path(next(part for part in command if part.startswith("--file=")).removeprefix("--file=")).write_bytes(content)
			if fails :
				raise fails

		with patch.object(subprocess, "run", pg_dump) :
			return backup.backup(self.folder)

	def files(self) -> list[str] :
		return sorted(path.name for path in self.folder.iterdir())

	def test_keeps_the_newest_three(self) :
		self.folder.mkdir()
		for day in range(1, 5) :
			(self.folder / f"forummanager-2020010{day}-000000.dump").write_text("old")
		(self.folder / "mine.dump").write_text("someone else's file")
		made = self.make()
		self.assertEqual(made.read_bytes(), b"data")
		self.assertEqual(self.files(), ["forummanager-20200103-000000.dump", "forummanager-20200104-000000.dump", made.name, "mine.dump"])

	def test_the_password_is_not_in_the_command(self) :
		self.make()
		self.assertEqual(self.env["PGPASSWORD"], backup.engine.url.password)
		self.assertNotIn(backup.engine.url.password, self.command)
		self.assertEqual(self.command[-1], backup.engine.url.database)

	def test_a_failed_backup_leaves_nothing_and_keeps_the_old_ones(self) :
		self.folder.mkdir()
		(self.folder / "forummanager-20200101-000000.dump").write_text("old")
		for problem in ({"fails" : subprocess.CalledProcessError(1, "pg_dump")}, {"content" : b""}, {"fails" : FileNotFoundError()}) :
			with self.subTest(problem), self.assertRaises(Exception) :
				self.make(**problem)
			self.assertEqual(self.files(), ["forummanager-20200101-000000.dump"])

	def test_says_what_is_wrong(self) :
		for problem, says in ((FileNotFoundError(), "isn't installed"), (subprocess.CalledProcessError(1, "pg_dump"), "No backup was made")) :
			said = io.StringIO()
			with patch.object(backup, "backup", side_effect=problem), contextlib.redirect_stdout(said) :
				self.assertEqual(backup.main(), 1)
			self.assertIn(says, said.getvalue())


if __name__ == "__main__" :
	unittest.main()
