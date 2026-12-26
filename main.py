# dependencies included in requrements.txt. To install do pip -r requirements.txt
# (or for a specific python version: python3.10 -m pip -r requirements.txt)
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

import discord
import sentry_sdk
from discord.ext import commands
from discord_py_utilities.exceptions import NoPermissionException
from dotenv import load_dotenv
from sentry_sdk.integrations.logging import LoggingIntegration
from sqlalchemy.orm import Session

import api
from classes.kernel import EmbedReplies
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import KeyNotFound
from classes.kernel.Queue import Queue
from classes.kernel.startup import first_ready, shard_count
from classes.sentry_privacy import DATA_COLLECTION, scrub_breadcrumb, scrub_event
from classes.support.Transformers import ChannelAccessError
from classes.support.devroom import notify_audit, notify_dev
from data.env.loader import env, load_environment
from project.data import BOT_NAME, VERSION
from views.engagement.SuggestionVote import SuggestionVote
from views.forum.PostCompanion import CompanionButton
from views.moderation.QuarantineAlert import RestoreButton
from views.moderation.RestoreChannels import RestoreChannelsButton
from views.moderation.SpamBotAlert import SpamBotButton
from views.roles.RolePanelView import RolePanelButton, RolePanelSelect
from views.staffmode.ApprovalView import AnswerButton
from views.staffmode.UndoDelete import UndoDeleteButton
from views.tickets.ErasureReview import ReviewButton
from views.tickets.ModmailControls import ModmailButton, ServerPicker
from views.tickets.TicketControls import TicketControl
from views.tickets.TicketPanel import TicketButton

# loads env and variables
load_environment()

# Exceptions caused by a server's own setup (missing Discord permissions, an unset or deleted config channel),
# not by a bug in the bot. The code that raises them tells the server what to fix; reporting them to Sentry
# only creates noise, so they are dropped before they become issues.
SENTRY_IGNORED_EXCEPTIONS = (
	discord.Forbidden,  # 403 Missing Permissions
	NoPermissionException,
	ChannelAccessError,
	KeyNotFound,
)


def _sentry_before_send(event, hint) :
	"""Drops server-setup faults so only real bugs reach Sentry, then scrubs the rest."""
	exc_info = hint.get("exc_info")
	if exc_info is not None and isinstance(exc_info[1], SENTRY_IGNORED_EXCEPTIONS) :
		return None
	return scrub_event(event, hint)


# Sentry, set up like Banwatch's (sentry-sdk 3.x). Post content, thread titles and usernames must not reach Sentry: see
# classes/sentry_privacy.py before loosening any of this. Without SENTRY_DSN nothing is sent.
sentry_sdk.init(
	dsn=env("SENTRY_DSN") or None,
	# 3.x collects user info, IPs and unscrubbed local variables by default; DATA_COLLECTION turns that off.
	data_collection=DATA_COLLECTION,
	before_breadcrumb=scrub_breadcrumb,
	integrations=[
		# WARNING+ as breadcrumbs (the INFO stream names users and quotes command arguments), ERROR+ as issues;
		# level=None keeps log records out of Sentry Logs.
		LoggingIntegration(breadcrumb_level=logging.WARNING, level=None, event_level=logging.ERROR),
	],
	# Tags every issue with the running version and prod/dev, so the dashboard can filter and tell releases apart.
	environment="development" if str(env("DEBUG", "FALSE")).upper() == "TRUE" else "production",
	release=VERSION,
	before_send=_sentry_before_send,
)

# Creates database
from database import database

database.database().create()
session = Session(database.engine)


# declares the bots intent, these are required to view message content and the members in the guild.
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
# this sets your bots activity
activity = discord.Activity(type=discord.ActivityType.watching, name="over SERVER NAME")
# How many messages the bot remembers, in memory only and for all servers together. The message log
# (listeners/MessageLogs.py) can show the text of a deleted or edited message only while it is remembered. A message
# takes 1 to 3 KB, so this is about 10 to 30 MB; discord.py's own default is 1000.
MESSAGE_CACHE = 10_000
# Sharded like the sister bots: 5 shards, 1 while DEBUG is TRUE.
bot = commands.AutoShardedBot(command_prefix="fm?", case_insensitive=False, intents=intents, activity=activity,
                              shard_count=shard_count(), max_messages=MESSAGE_CACHE)


# From here on, everything the bot says is in an embed.
EmbedReplies.install()


# Api imports, this allows you to run the bot as an api if required. This is 100% optional.

@asynccontextmanager
async def lifespan(app: FastAPI) :
	# Starts the bot in an async task, make sure to turn API to TRUE in the .env file to use this feature.
	async def run_bot() :
		try :
			await bot.start(env('TOKEN'))
		except asyncio.CancelledError :
			# Graceful cancellation
			await bot.close()
			raise
		except Exception as e :
			print(e)
			logging.error(f"Failed to start {BOT_NAME}: {e}", exc_info=True)


	logging.info("Starting bot...")
	bot_task = asyncio.create_task(run_bot())
	logging.info("Bot started.")
	app.state.bot = bot
	try :
		yield
	finally :
		# Trigger shutdown if still running
		if not bot.is_closed() :
			await bot.close()
		# Ensure the task finishes
		if not bot_task.done() :
			bot_task.cancel()
			try :
				await bot_task
			except asyncio.CancelledError :
				pass

app = FastAPI(lifespan=lifespan,
              docs_url=None,
              redoc_url=None,
              openapi_url=None,
              )
routers = []
# Loops through all the routers in the api folder and includes them in the FastAPI app.
for router in api.__all__ :
	try :
		app.include_router(getattr(api, router))
		routers.append(router)
	except Exception as e :
		logging.error(f"Failed to load {router}: {e}")


async def send_startup_notification() :
	# notify_dev never raises, so a missing, empty or wrong DEVCHANNEL can't keep on_ready from syncing the commands.
	await notify_dev(bot, f"{BOT_NAME} version {VERSION} is in {len(bot.guilds)} servers and has started up successfully!")


@bot.event
async def on_ready() :
	AccessControl().reload()
	# on_ready runs again after every reconnect; the rest is once per start.
	if not first_ready() :
		return
	await send_startup_notification()
	# Synchronises the slash commands with Discord through the queue, ahead of normal tasks.
	Queue().add(bot.tree.sync(), priority=2)
	logging.info(f"Start-up done: {len(bot.guilds)} servers on {bot.shard_count} shards.")
	print("Commands synced, start up _done_")


# Grabs all the modules from the specified folders and loads them.
@bot.event
async def setup_hook() :
	# Companion-message buttons are matched by custom id, so they keep working after a restart.
	bot.add_dynamic_items(CompanionButton)
	bot.add_dynamic_items(RolePanelButton, RolePanelSelect)
	bot.add_dynamic_items(TicketButton, TicketControl, ModmailButton, ServerPicker)
	bot.add_dynamic_items(ReviewButton)
	bot.add_dynamic_items(RestoreButton)
	bot.add_dynamic_items(RestoreChannelsButton)
	bot.add_dynamic_items(SpamBotButton)
	bot.add_dynamic_items(SuggestionVote)
	bot.add_dynamic_items(AnswerButton, UndoDeleteButton)
	directories = ["modules", "listeners", "tasks"]
	loaded = []
	for directory in directories :
		try :
			# Loop through all the files in the directory, and load them.
			for filename in os.listdir(directory) :

				if filename.endswith('.py') :
					await bot.load_extension(f"{directory}.{filename[:-3]}")
					loaded.append(f"{directory}.{filename[:-3]}")
				else :
					logging.info(f'Unable to load {filename[:-3]} in {directory}')
		except FileNotFoundError :
			os.mkdir(directory)
			pass
	logging.info(f'Loaded {len(loaded)} modules: {", ".join(loaded)}')


@bot.event
async def on_guild_join(guild: discord.Guild) -> None :
	# #status is public, so it gets the count only. Server and owner details go to the staff-only AUDIT channel.
	membercount = len([m for m in guild.members if not m.bot])
	await notify_dev(bot, f"{BOT_NAME} is now in {len(bot.guilds)} servers! Thank you for using {BOT_NAME}!")
	await notify_audit(bot, f"{BOT_NAME} is now in {len(bot.guilds)} servers! It just joined:"
	                        f"\nGuild: `{guild}({guild.id})`"
	                        f"\nOwner: `{guild.owner}({guild.owner_id})`"
	                        f"\nMember count: {membercount}")


# runs the bot with the token
if env('API') != "TRUE" :

	bot.run(env('TOKEN'))
