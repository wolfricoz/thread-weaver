"""Logs all the happenings of the bot.

This module:
- Configures Python logging (file + console).
- Writes logs/log.txt, rotated at midnight with 6 days of history, so no log line is kept over the 7 days the
  privacy policy promises (the daily retention runner also deletes dated log files as a backstop).
- Uses a SafeFormatter to avoid issues when log messages mix %-style formatting.
- Applies a GatewayPreFormatFilter to work around known discord.gateway formatting mismatches.
- Provides a Logging Cog that centralizes error handling and logs command usage.
- Reports unexpected command errors to Sentry (scrubbed by classes/sentry_privacy.py) and puts the event id in
  the AUDIT notice and the user's failure message, so a report can be matched to its Sentry issue.

Notes for new programmers:
- The bot's DEVCHANNEL (public #status) and AUDIT (staff-only) channel IDs are expected in the environment.
  Error reports name the server and user, so they go to AUDIT (classes/support/devroom.py).
- Rotated log files are logs/log.txt.MM-DD-YYYY.
- We purposely do not raise errors in the cog error handlers — they are intended to report to the AUDIT channel and inform users.
"""
import io
import logging
import os
import time
import traceback
from logging.handlers import TimedRotatingFileHandler
from sys import platform

import discord.utils
import sentry_sdk
from discord import Interaction, app_commands
from discord.app_commands import AppCommandError, CheckFailure, command
from discord.ext import commands
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.sentry_privacy import redact_arguments
from classes.support import ErrorNotices, RetentionPolicy
from classes.support.Transformers import ChannelAccessError
from classes.support.devroom import notify_audit
from dotenv import load_dotenv

from data.env.loader import env
from project.data import BOT_NAME
from classes.dashboard import StorePurchases
from classes.kernel.AccessControl import PremiumOnly
from classes.kernel.Modules import ModuleDisabled

# We load 'main.env' so logging can start using any environment values that might be used
# by the logging configuration or subsequent code. The timezone handling ensures timestamps
# in logs are in America/New_York (change to your preferred zone).
load_dotenv('main.env')

count = 0
# Set timezone environment variable used by time.strftime and optionally time.tzset on Linux.
os.environ['TZ'] = 'America/New_York'
if platform == "linux" or platform == "linux2" :
	time.tzset()

LOG_DIR = "logs"
LOG_FILE = os.path.join(LOG_DIR, "log.txt")
# Rotated at midnight. Keeping 6 old files means the oldest line is at most 7 days old when its file is deleted,
# which is what the privacy policy promises (the sister bots keep 7).
LOG_BACKUP_DAYS = 6


class SafeFormatter(logging.Formatter) :
	"""A logging.Formatter subclass that avoids TypeError on mixed %-format args."""

	def format(self, record: logging.LogRecord) -> str :
		"""The Discord library (and some others) may emit records whose format style and args don't match;
		this falls back to stringifying the message instead of crashing the logging machinery."""
		try :
			return super().format(record)
		except TypeError :
			# Fallback: flatten message and drop args to avoid recursive failure.
			record.msg = str(record.msg)
			record.args = ()
			return super().format(record)


class GatewayPreFormatFilter(logging.Filter) :
	"""Filter to pre-format known discord.gateway heartbeat warnings."""

	def filter(self, record: logging.LogRecord) -> bool :
		"""The gateway sometimes mixes mapping-style tokens (e.g. '%(sid)s') with tuple-style args, which
		breaks formatting; this does a best-effort pre-render to avoid TypeErrors later."""
		if record.name == "discord.gateway" :
			# If mapping style tokens present but args is a tuple, render safely.
			if "%(" in str(record.msg) and isinstance(record.args, tuple) :
				try :
					# Known pattern: "Shard ID %s heartbeat blocked for more than %s seconds."
					# If it accidentally became mapping style somewhere, force manual format.
					if "%s" in record.msg :
						record.msg = record.msg % record.args  # pre-render
						record.args = ()
					else :
						# Mapping placeholders but tuple args: best-effort substitution.
						tuple_args = record.args
						record.msg = record.msg.replace("%(sid)s", str(tuple_args[0] if len(tuple_args) > 0 else "?"))
						record.msg = record.msg.replace("%(total)s", str(tuple_args[1] if len(tuple_args) > 1 else "?"))
						record.args = ()
				except Exception :
					# If anything goes wrong here, drop args to avoid crashing the logger.
					record.args = ()
		return True


os.makedirs(LOG_DIR, exist_ok=True)


def make_file_handler(path: str = LOG_FILE) -> TimedRotatingFileHandler :
	"""The log file handler: a new file at midnight, LOG_BACKUP_DAYS old files kept, older ones deleted by the
	handler itself (also when the bot runs for weeks without a restart)."""
	handler = TimedRotatingFileHandler(path, when="midnight", backupCount=LOG_BACKUP_DAYS, encoding="utf-8",
	                                   delay=True)
	handler.suffix = "%m-%d-%Y"
	return handler


# Set up handlers: a rotating file handler for persistent logs and a stream handler for console.
handlers = [
	make_file_handler(),
	logging.StreamHandler()
]

# Use the SafeFormatter defined above to avoid formatting crashes.
safe_fmt = SafeFormatter('(%(asctime)s) %(levelname)s: %(message)s',
                         datefmt='%d/%m/%Y, %H:%M:%S')

for h in handlers :
	h.setFormatter(safe_fmt)

# Apply handlers to the root logger.
logging.basicConfig(handlers=handlers, level=logging.INFO, force=True)

# Root level loggers configuration (silence or set levels for noisy libraries).
logging.getLogger().setLevel(logging.INFO)

logging.info("\n----------------------------------------------------"
             "\nbot started at: %s\n"
             "----------------------------------------------------", time.strftime('%c %Z'))

# Optional base URL to build a clickable Sentry link from an event id, e.g. https://your-org.sentry.io/issues/?query=
SENTRY_URL = env("SENTRY_URL")


def error_file(text: str) -> discord.File :
	"""An error.txt built in memory, so concurrent errors don't overwrite a shared file on disk."""
	return discord.File(io.BytesIO(text.encode('utf-8')), ErrorNotices.FILE_NAME)


logger = logging.getLogger('discord')
logger.setLevel(logging.INFO)
logger2 = logging.getLogger('sqlalchemy')
logger2.setLevel(logging.WARN)


# Attach the filter to the gateway logger (after handlers exist)


class Logging(commands.Cog) :
	def __init__(self, bot) :
		"""Cog constructor.

		We keep a reference to the bot and a saved tree.on_error in order to
		attach our own application-command error handler when the cog loads.
		"""
		self._old_tree_error = None
		self.bot = bot

	@staticmethod
	def _format_options(interaction: Interaction) -> str :
		"""The command's options for logs and Sentry, with free text redacted (classes/sentry_privacy.py)."""
		try :
			return redact_arguments(interaction.data.get("options"))
		except AttributeError :
			return "No data"

	@staticmethod
	def _capture(error: BaseException, *, guild, user, command_name: str | None, arguments: str) -> str | None :
		"""Reports an unexpected error to Sentry with context; returns the event id (None without Sentry)."""
		with sentry_sdk.new_scope() as scope :
			if guild is not None :
				scope.set_tag("guild.id", guild.id)
				scope.set_context("guild", {"name" : guild.name, "id" : guild.id})
			if user is not None :
				# The id ties an error to a support ticket; the username adds nothing to that.
				scope.set_user({"id" : user.id})
			if command_name is not None :
				scope.set_tag("command", command_name)
			scope.set_context("command", {"name" : command_name, "arguments" : arguments})
			return sentry_sdk.capture_exception(error)

	async def _notify_audit(self, header: str, event_id: str | None, tb: str) -> None :
		"""Posts an error to the staff-only AUDIT channel with its Sentry reference, or the traceback as a file
		when Sentry isn't configured. The header names the server and user, so never the public #status channel. They are
		deleted after 90 days (classes/support/ErrorNotices.py), which knows them by the reference and the file's name."""
		if event_id :
			reference = f"\n{ErrorNotices.reference(event_id)}"
			if SENTRY_URL :
				reference += f"\n{SENTRY_URL}{event_id}"
			await notify_audit(self.bot, f"{header}{reference}")
			return
		await notify_audit(self.bot, header, file=error_file(tb))

	@commands.Cog.listener("on_command_error")
	async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) :
		"""Handles errors raised during chat (text prefix) commands.

		- Sends friendly messages for common user errors (missing arguments, checks).
		- Logs and reports unexpected exceptions to the staff-only AUDIT channel.
		"""
		if isinstance(error, commands.MissingRequiredArgument) :
			await ctx.send("Please fill in the required arguments")
		elif isinstance(error, commands.CommandNotFound) :
			# Ignore unknown commands silently.
			pass
		elif isinstance(error, commands.CheckFailure) :
			await ctx.send("You do not have permission")
		elif isinstance(error, commands.MemberNotFound) :
			await ctx.send("User not found")
		else :
			# Unexpected error: Sentry, then the staff-only AUDIT channel.
			guild = ctx.guild
			command_name = ctx.command.name if ctx.command else "unknown"
			guild_label = f"{guild.name} {guild.id}" if guild else f"DM {ctx.author.id}"
			event_id = self._capture(error, guild=guild, user=ctx.author, command_name=command_name, arguments="")
			logger.warning(f"\n{guild_label} {command_name}: {error}")
			await self._notify_audit(f"{guild_label}: {ctx.author}: {command_name}", event_id,
			                         "".join(traceback.format_exception(error)))

	def cog_load(self) :
		"""Replace the bot.tree on_error with our own error handler when cog loads."""
		tree = self.bot.tree
		self._old_tree_error = tree.on_error
		tree.on_error = self.on_app_command_error
		RetentionPolicy.register("error notices", ErrorNotices.RETENTION_DAYS, lambda days : ErrorNotices.queue_purge(self.bot, days))

	def cog_unload(self) :
		"""Restore the previous on_error when cog unloads."""
		tree = self.bot.tree
		tree.on_error = self._old_tree_error

	async def on_fail_message(self, interaction: Interaction, message: str, **extra) :
		"""Tells whoever ran the command that it failed. Only they see it, as in Banwatch: the message can name what they
		typed or who they can't act on. If they can't be reached, that is logged and nothing is posted anywhere else."""
		try :
			if interaction.response.is_done() :
				await interaction.followup.send(message, ephemeral=True, **extra)
			else :
				await interaction.response.send_message(message, ephemeral=True, **extra)
		except discord.DiscordException as e :
			logging.warning(f"Could not tell {interaction.user.id} that their command failed: {type(e).__name__}")

	async def explain_channel_transformer_error(self, error: app_commands.TransformerError) -> str :
		"""Work out *why* a channel/thread option could not be resolved, and say so.

		Discord sends channel options as a partial object that discord.py resolves against the
		bot's cache. Resolution returns None when the channel is not in cache, which happens for
		two very different reasons: the bot cannot see the channel at all, or the channel is real
		but uncached (archived threads are the common case, since only active threads are cached).
		We fetch it from the API to tell those apart and give the user something actionable.
		"""
		value = error.value
		name = discord.utils.escape_markdown(str(getattr(value, 'name', value)))
		generic = f"Could not resolve `{name}`. Please pick it from the list Discord suggests, or use its ID."
		if not hasattr(value, 'fetch') :
			return generic

		try :
			resolved = await value.fetch()
		except discord.Forbidden :
			return (f"I can't access `{name}`. {BOT_NAME} is missing the **View Channel** permission there "
			        f"(or its parent channel). Grant it access and run the command again.")
		except discord.NotFound :
			return f"`{name}` no longer exists — it was probably deleted."
		except discord.HTTPException as e :
			logging.warning(f"Could not fetch channel {getattr(value, 'id', '?')} while handling a TransformerError: {e}")
			return generic

		# The channel exists and we can fetch it, so check the permissions the command will need.
		try :
			missing = check_missing_channel_permissions(resolved, ["view_channel", "read_message_history"])
		except Exception as e :
			logging.warning(f"Could not check permissions for {resolved!r}: {e}")
			missing = []
		if missing :
			pretty = ", ".join(f"**{perm.replace('_', ' ').title()}**" for perm in missing)
			return f"I can't access `{name}`. {BOT_NAME} is missing {pretty} in that channel."

		if isinstance(resolved, discord.Thread) and resolved.archived :
			return (f"`{name}` is archived, so it isn't loaded and Discord can't hand it to the command. "
			        f"Unarchive it (or post in it) and run the command again.")

		return generic

	async def on_app_command_error(
			self,
			interaction: Interaction,
			error: AppCommandError
	) :
		"""Application-command (slash command) error handler.

		This tries to interpret many common error types and respond/help the user,
		and otherwise sends a traceback to the staff-only AUDIT channel.
		"""
		formatted_data = self._format_options(interaction)
		# CheckFailures too, but with their own message: the command's module is off here, or the server has no premium.
		if isinstance(error, PremiumOnly) :
			return await self.on_fail_message(interaction, str(error), view=StorePurchases.premium_buttons())
		if isinstance(error, ModuleDisabled) :
			return await self.on_fail_message(interaction, str(error))
		if isinstance(error, CheckFailure) :
			return await self.on_fail_message(interaction, "You do not have permission.")

		# CommandInvokeError/TransformerError wrap the real exception in .original, but not
		# every AppCommandError has that attribute (e.g. TransformerError), so unwrap safely.
		original = getattr(error, 'original', None)

		if isinstance(original, discord.Forbidden) :
			return await self.on_fail_message(interaction,
			                                  f"The bot does not have sufficient permission to run this command. Please check: \n* if the bot has permission to post in the channel \n* if the bot is above the role its trying to assign\n* If trying to ban, ensure the bot has the ban permission")

		# Raised by our own channel transformers, which already worked out what to tell the user.
		if isinstance(error, ChannelAccessError) :
			return await self.on_fail_message(interaction, str(error))

		if isinstance(error, app_commands.TransformerError) :
			# The option could not be resolved (usually an uncached channel or a stale autocomplete pick).
			if error.type is discord.AppCommandOptionType.channel :
				return await self.on_fail_message(interaction, await self.explain_channel_transformer_error(error))
			target = getattr(error.type, 'name', 'value').replace('_', ' ')
			return await self.on_fail_message(interaction,
			                                  f"Failed to read `{discord.utils.escape_markdown(str(error.value))}` as a {target}. Please pick it from the list Discord suggests, or use its ID.")
		if isinstance(error, commands.MemberNotFound) :
			return await self.on_fail_message(interaction, "User not found.")
		if isinstance(error, discord.Forbidden) :
			return await self.on_fail_message(interaction,
			                                  f"The bot does not have sufficient permission to run this command. Please check: \n* if the bot has permission to post in the channel \n* if the bot is above the role its trying to assign")

		# Unexpected error path: Sentry, the user's notice (with the reference), then the staff-only AUDIT channel.
		guild = interaction.guild
		command_name = interaction.command.name if interaction.command else "unknown"
		guild_label = f"{guild.name} {guild.id}" if guild else f"DM {interaction.user.id}"
		tb = "".join(traceback.format_exception(error))
		event_id = self._capture(error, guild=guild, user=interaction.user, command_name=command_name,
		                         arguments=formatted_data)
		logger.warning(f"\n{guild_label} {command_name} with arguments {formatted_data}: {tb}")

		# Not the error itself: it can quote other members' data, and it doesn't help whoever ran the command.
		notice = "Something went wrong, so this command didn't finish. Please report this to Rico."
		if event_id :
			notice += f"\n(ref: `{event_id}`)"
		await self.on_fail_message(interaction, notice)
		await self._notify_audit(f"{guild_label}: {interaction.user}: {command_name} with arguments {formatted_data}",
		                         event_id, tb)
		return None

	@commands.Cog.listener(name='on_command')
	async def print(self, ctx: commands.Context) :
		"""Logs when a chat command is invoked (for auditing)."""
		server = ctx.guild
		user = ctx.author
		commandname = ctx.command
		logging.debug(f'\n{server.name}({server.id}): {user}({user.id}) issued command: {commandname}')

	@commands.Cog.listener(name='on_app_command_completion')
	async def appprint(self, interaction: Interaction, commandname: command) :
		"""Logs when an app (slash) command completes. Tries to include arguments."""
		server = interaction.guild
		user = interaction.user
		location = f"{server.name}({server.id})" if server else f"DM({user.id})"
		name = getattr(commandname, "name", "unknown")
		logging.debug(f'\n{location}: {user}({user.id}) issued appcommand: `{name}` with arguments: '
		              f'{self._format_options(interaction)}')
		sentry_sdk.add_breadcrumb(category="command", level="info", message=f"{name} by {user.id} in {location}")


async def setup(bot) :
	"""Adds the Logging cog to the bot. This is loaded by the bot at startup."""
	await bot.add_cog(Logging(bot))
