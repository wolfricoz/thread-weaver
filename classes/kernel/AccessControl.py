"""Who may use what: the bot's own staff, premium servers, and the servers in the beta.

The beta runs on a bot of its own, with its own token and database (overhaul item 99-6). Only BETA_BOT=TRUE in its .env
makes a process the beta bot. There, every module is off on servers that a developer didn't add with /dev beta add
(Modules.is_enabled). On any other bot the list isn't even read, so it changes nothing. It lives in a table of its own
instead of a config key, because servers can change their own settings.
"""
import logging
import os

import discord
from discord import app_commands

from classes.support.singleton import Singleton
from data.env.loader import env
from database.transactions.BetaTransactions import BetaTransactions
from database.transactions.ServerTransactions import ServerTransactions
from database.transactions.StaffTransactions import StaffTransactions


def is_beta_bot() -> bool :
	"""Whether this process is the beta bot (BETA_BOT in .env)."""
	return str(env("BETA_BOT", "FALSE")).strip().upper() == "TRUE"


class PremiumOnly(app_commands.CheckFailure) :
	"""A premium command was used on a server without premium. modules/logs.py answers with its text."""


class AccessControl(metaclass=Singleton) :
	staff: dict = {

	}
	premium: list = []
	beta: list = []

	def __init__(self) :
		self.add_staff_to_dict()
		self.add_premium_to_dict()
		self.reload_beta()

	def reload(self) :
		self.add_staff_to_dict()
		self.add_premium_to_dict()
		self.reload_beta()

	def add_staff_to_dict(self) :
		self.staff = {}
		staff_members = StaffTransactions().get_all()
		for staff in staff_members :
			role = staff.role.lower()
			if role in self.staff :
				self.staff[role].append(staff.uid)
				continue
			self.staff[role] = [staff.uid]
		logging.info("Staff information has been reloaded:")
		logging.info(self.staff)

	def add_premium_to_dict(self) :
		self.premium = ServerTransactions().get_premium_ids()
		logging.info("Premium information has been reloaded:")
		logging.info(self.premium)

	def reload_premium(self) :
		self.add_premium_to_dict()

	def reload_beta(self) :
		self.beta = BetaTransactions().ids() if is_beta_bot() else []

	def access_owner(self, user_id: int) -> bool :
		return True if user_id == int(os.getenv('OWNER')) else False

	def access_all(self, user_id: int) -> bool :
		return True if user_id in self.staff.get('dev', []) or user_id in self.staff.get('rep', []) else False

	def access_dev(self, user_id: int) -> bool :
		return True if user_id in self.staff.get('dev', []) else False

	def check_access(self, role="") :
		def pred(interaction: discord.Interaction) -> bool:
			match role.lower() :
				case "owner" :
					return self.access_owner(interaction.user.id)
				case "dev" :
					return self.access_dev(interaction.user.id)
				case _ :
					return self.access_all(interaction.user.id)
		return app_commands.check(pred)

	def check_premium(self):
		def pred(interaction: discord.Interaction) -> bool:
			if not self.is_premium(interaction.guild.id) :
				raise PremiumOnly("This command is only for premium servers.")
			return True

		return app_commands.check(pred)

	def is_premium(self, guild_id: int) -> bool :
		"""Check if a guild has premium access."""
		return guild_id in self.premium

	def outside_beta(self, guild_id: int) -> bool :
		"""True only on the beta bot, for a server that isn't in the beta."""
		return is_beta_bot() and guild_id not in self.beta
