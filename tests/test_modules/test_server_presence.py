"""Tests for servers the bot has left (classes/support/ServerPresence.py): marked, purged after 30 days, and kept when
they come back."""
import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from classes.kernel.ConfigData import ConfigData
from classes.support import ServerPresence
from database.database import Base, Servers, SessionLocal, create_bot_database, drop_bot_database
from database.transactions.ServerTransactions import ServerTransactions
from tasks.ServerTasks import ServerTasks

HERE, GONE = 11, 12


def bot_in(*ids, ready=True) :
	guilds = [SimpleNamespace(id=i, name=f"S{i}", member_count=3, owner=SimpleNamespace(id=1, name="owner")) for i in ids]
	return SimpleNamespace(guilds=guilds, is_ready=lambda : ready)


class TestServerPresence(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		for server_id in (HERE, GONE) :
			ServerTransactions().add(server_id, "owner", "name", 3, "")
		ConfigData().reload()

	def tearDown(self) :
		drop_bot_database()

	def marked(self, server_id) -> bool :
		return ServerTransactions().get(server_id).deleted_at is not None

	def leave(self, days: int) :
		with SessionLocal() as session :
			session.get(Servers, GONE).deleted_at = datetime.now() - timedelta(days=days)
			session.commit()

	def test_only_servers_the_bot_left_are_marked(self) :
		self.assertEqual(ServerPresence.mark_left(bot_in(HERE)), 1)
		self.assertTrue(self.marked(GONE))
		self.assertFalse(self.marked(HERE))
		self.assertEqual(ServerPresence.mark_left(bot_in(HERE)), 0, "the 30 days don't start again")

	def test_nothing_is_marked_before_the_bot_knows_its_servers(self) :
		self.assertEqual(ServerPresence.mark_left(bot_in()), 0)
		self.assertEqual(ServerPresence.mark_left(bot_in(HERE, ready=False)), 0)

	def test_a_server_that_comes_back_keeps_its_data(self) :
		ConfigData().add_key(GONE, "CHANGES_LOG", "5", overwrite=True)
		self.leave(20)
		ConfigData().reload()
		self.assertTrue(ServerPresence.restore(GONE))
		self.assertEqual(str(ConfigData().get_key(GONE, "CHANGES_LOG")), "5")
		self.assertEqual(ServerTransactions().purge_expired(0), 0)
		self.assertFalse(ServerPresence.restore(GONE))

	def test_the_hourly_update_marks_and_restores(self) :
		self.leave(20)
		task = ServerTasks.__new__(ServerTasks)
		task.bot = bot_in(GONE)
		told = AsyncMock()
		with patch("tasks.ServerTasks.Servers.update_servers", told), \
				patch("tasks.ServerTasks.PermissionNotice.check_guild", AsyncMock()), patch("tasks.ServerTasks.AccessControl") :
			asyncio.run(ServerTasks.update_servers.coro(task))
		self.assertFalse(self.marked(GONE))
		self.assertTrue(self.marked(HERE))
		self.assertEqual({row.id : row.active for row in told.await_args.args[0]}, {HERE : False, GONE : True})

	def test_every_table_of_a_server_goes_with_it(self) :
		for table in Base.metadata.tables.values() :
			for key in table.foreign_keys :
				if key.column.table.name == "servers" :
					self.assertEqual(key.ondelete, "CASCADE", f"{table.name}.{key.parent.name}")


if __name__ == "__main__" :
	unittest.main()
