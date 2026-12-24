"""What the automod tests share: a server with the Automod module on, stubbed members and messages, and a queue that is
drained by hand. The rules, cases and infractions are in the test database."""
import itertools
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from database.database import create_bot_database, drop_bot_database

# Importing the parts below runs AccessControl(), which reads the staff table.
create_bot_database()

from classes.automod import Engine, Rules  # noqa: E402
from classes.kernel import Modules, StaffScopes  # noqa: E402
from classes.kernel.ConfigData import ConfigData  # noqa: E402
from classes.kernel.Queue import Queue  # noqa: E402
from classes.moderation import PunishmentDMs  # noqa: E402
from classes.moderation.PunishmentDMs import DmStatus  # noqa: E402
from database.transactions.AutoModInfractionTransactions import AutoModInfractionTransactions  # noqa: E402
from database.transactions.CaseTransactions import CaseTransactions  # noqa: E402
from database.transactions.ServerTransactions import ServerTransactions  # noqa: E402

GUILD, OTHER_GUILD = 1901, 1902
OWNER, BOT, MEMBER, STAFF = 1, 2, 3, 4
CHANNEL, ELSEWHERE, CATEGORY = 60, 61, 62
ROLE = 40
FORBIDDEN = discord.Forbidden(SimpleNamespace(status=403, reason=""), "no")
_ids = itertools.count(7000)


class AutomodTestCase(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		for guild_id in (GUILD, OTHER_GUILD) :
			ServerTransactions().add(guild_id, "owner", "server", 1, "")
		self.addCleanup(drop_bot_database)
		self.addCleanup(self.forget)
		self.forget()
		self.addCleanup(patch.stopall)
		self.config = {Modules.get(Modules.AUTOMOD).key : "ENABLED"}
		patch.dict(ConfigData().data, {str(GUILD) : self.config, str(OTHER_GUILD) : dict(self.config)}).start()
		patch.object(Engine, "_handlers", []).start()
		patch.object(PunishmentDMs, "send", AsyncMock(return_value=(DmStatus.OFF, None))).start()
		self.notice = patch.object(Engine.PermissionNotice, "notify", AsyncMock()).start()
		self.logged = []
		patch.object(Engine.LogRouter, "post", side_effect=self.log).start()
		self.logging_on = False  # the Logging module: without it only automod's own entries arrive
		self.guild = SimpleNamespace(id=GUILD, owner_id=OWNER, name="Home", member_count=5, channels={}, vanity_url_code=None)
		self.guild.get_channel = self.guild.get_channel_or_thread = self.guild.channels.get
		self.guild.get_role = lambda role_id : None
		self.guild.me = self.person(BOT, 50, moderate_members=True, kick_members=True, manage_messages=True)
		self.member = self.person(MEMBER, 10)
		self.channel = self.make_channel(CHANNEL)
		self.elsewhere = self.make_channel(ELSEWHERE)

	@staticmethod
	def forget() :
		for task in Queue().get_queue_items() :
			task.close()
		Queue().clear()
		Engine.reset()
		Rules._cache.clear()
		Rules._failed.clear()
		StaffScopes.clear_cache()

	def log(self, guild, category, entry, *, carry_over=False, own_channel=None) :
		if not carry_over and not self.logging_on :
			return False
		self.logged.append(entry)
		return True

	def person(self, user_id, rank=10, roles=(), bot=False, **permissions) :
		person = MagicMock(spec=discord.Member, id=user_id, mention=f"<@{user_id}>", guild=self.guild, bot=bot,
		                   top_role=rank, timed_out_until=None, roles=[SimpleNamespace(id=i) for i in roles],
		                   guild_permissions=discord.Permissions(**permissions))
		person.edit = AsyncMock(return_value=person)
		person.kick = AsyncMock()
		return person

	def make_channel(self, channel_id, spec=discord.TextChannel, parent=None, **options) :
		channel = MagicMock(spec=spec, id=channel_id, guild=self.guild, **{"category_id" : None} | options)
		if parent is not None :  # MagicMock's own argument has the same name
			channel.parent = parent
		channel.delete_messages = AsyncMock()
		channel.permissions_for = lambda who : discord.Permissions(send_messages=True)
		self.guild.channels[channel_id] = channel
		return channel

	def message(self, text="hello", author=None, channel=None, message_id=None, kind=discord.MessageType.default,
	            attachments=(), snapshots=(), poll=None, edited=False, **options) :
		channel = channel or self.channel
		now = datetime.now(timezone.utc)
		message = MagicMock(spec=discord.Message, id=message_id or next(_ids), content=text, channel=channel,
		                    author=author or self.member, type=kind, attachments=list(attachments),
		                    message_snapshots=list(snapshots), poll=poll, stickers=[], mention_everyone=False,
		                    raw_mentions=[], raw_role_mentions=[], webhook_id=None, created_at=now - timedelta(seconds=1),
		                    edited_at=now if edited else None, **options)
		message.guild = self.guild
		message.delete = AsyncMock()
		return message

	def add(self, kind, action="delete", duration=None, roles=None, channels=None, **settings) :
		row = Rules.add(GUILD, kind, settings, action, duration)
		if roles or channels :
			row = Rules.change(GUILD, row.id, roles=roles, channels=channels)
		return row

	async def send(self, message=None, **options) :
		"""What automod decides about a message, with everything that follows from it done."""
		self.last = message or self.message(**options)
		verdict = await Engine.check(self.last)
		await self.drain()
		return verdict

	async def removes(self, text="", **options) -> bool :
		return (await self.send(text=text, **options)).removed

	@staticmethod
	async def drain() :
		while not Queue().empty() :
			await Queue().start()

	@staticmethod
	def infractions(member_id=MEMBER) :
		return AutoModInfractionTransactions().for_member(member_id, GUILD)

	@staticmethod
	def cases(member_id=MEMBER) :
		return CaseTransactions().for_member(member_id, GUILD)

	@staticmethod
	def interaction(user, guild) :
		"""A command or button click; what is answered is in response and followup."""
		interaction = SimpleNamespace(user=user, guild=guild, guild_id=guild.id, channel=None, message=None)
		interaction.response = SimpleNamespace(
			is_done=lambda : interaction.response.defer.await_count + interaction.response.send_message.await_count > 0,
			**{name : AsyncMock() for name in ("send_message", "send_modal", "edit_message", "defer")})
		interaction.followup = SimpleNamespace(send=AsyncMock())
		return interaction
