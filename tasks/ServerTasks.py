import asyncio
import logging

from discord.ext import tasks
from discord.ext.commands import Bot, Cog
from discord_py_utilities.invites import check_guild_invites

from classes.dashboard.Servers import Servers
from classes.gdpr import Removal
from classes.kernel.AccessControl import AccessControl
from classes.support.PermissionNotice import PermissionNotice
from classes.support import RetentionPolicy, ServerPresence
from database.transactions.ServerTransactions import ServerTransactions


class ServerTasks(Cog) :
	bot: Bot | None = None

	def __init__(self, bot: Bot) :
		self.bot = bot
		# register tasks
		self.update_servers.start()
		self.enforce_retention.start()

	def cog_unload(self) -> None:
		# unregister tasks
		self.update_servers.cancel()
		self.enforce_retention.cancel()

	pass

	# this task will run every 30 minutes, you can change the time interval as needed!
	@tasks.loop(hours=1)
	async def update_servers(self) :
		# This is a sample task that runs every 30 minutes.
		logging.info("Updating server list...")
		count = 0

		# We set all the servers to inactive, this way we don't have to loop through the database and check which servers are still active.
		ServerTransactions().set_all_inactive()

		# Main loop of this function, it loops through all the servers the bot is in and updates the database with the current information. If the server is not in the database, it adds it.
		for guild in self.bot.guilds :
			if count % 10 == 0 :
				logging.info(f"Updated {count} servers...")
				await asyncio.sleep(0) # prevents blocking the event loop for too long
			count += 1
			db_guild = ServerTransactions().get(guild.id)

			try:
				if not db_guild:
					logging.info(f"Adding {guild.name} to the database...")
					ServerTransactions().add(guild.id, guild.owner.name , guild.name, guild.member_count, "", active=True)
					continue
				ServerPresence.restore(guild.id)
				ServerTransactions().update(
					guild.id,
					guild.owner.name,
					guild.name,
					guild.member_count,
					"", # We don't use invites currently, and the bot doesn't have permission so we're skipping them.
					owner_id=guild.owner.id,
					active=True
				)
			except Exception as e:
				logging.error(f"Failed to update {guild.name}: {e}", exc_info=True)
				continue
			# Notify the server if we're missing any core permissions. Throttled to
			# once per hour per distinct problem, so this hourly loop won't spam.
			await PermissionNotice.check_guild(guild)
		# sync all the active servers with the dashboard
		guilds = ServerTransactions().get_all(id_only=False)
		await Servers().update_servers(guilds)
		# After the dashboard heard that they're inactive: marked servers are left out of that list.
		if left := ServerPresence.mark_left(self.bot) :
			logging.info(f"Marked {left} servers I'm no longer in; their data is deleted in 30 days.")
		AccessControl().reload()
		logging.info(f"Updated {count} servers!")







	# Runs every feature's registered purge (classes/support/RetentionPolicy.py) with the period the privacy
	# policy states. Runs daily, the first time right after start-up.
	@tasks.loop(hours=24)
	async def enforce_retention(self) :
		logging.info("Enforcing data retention policy...")
		try :
			RetentionPolicy.run_all()
		except Exception as e :
			logging.error(f"Failed to enforce data retention policy: {e}", exc_info=True)
		# Members who asked for erasure (/gdpr removal) and whose 30 days are over.
		try :
			await Removal.purge_due(bot=self.bot)
		except Exception as e :
			logging.error(f"Failed to carry out data removals: {e}", exc_info=True)


	@update_servers.before_loop
	async def before_update_servers(self) :
		# Wait until the bot is ready before starting the task
		await self.bot.wait_until_ready()

	@enforce_retention.before_loop
	async def before_enforce_retention(self) :
		# Wait until the bot is ready before starting the task
		await self.bot.wait_until_ready()

async def setup(bot: Bot) :
	await bot.add_cog(
		ServerTasks(bot),
	)
