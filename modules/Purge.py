"""/purge: delete many messages at once, after a dry run. The work is done in classes/moderation/Purge.py."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext.commands import Bot
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.Triggers import BadPattern, MatchType, Trigger
from classes.kernel.Modules import MODERATION, ModuleCog
from classes.moderation import Purge
from classes.roles.RolePicks import say
from classes.support import Durations
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import PostChannelOption
from views.moderation.PurgeConfirm import PurgeConfirm, SILENT, preview

Age = app_commands.Range[str, 1, 50]


def _moment(text: str | None, now: datetime) -> datetime | None :
	"""That long ago. Raises BadPattern with the reason if the text isn't a duration."""
	if text is None :
		return None
	duration = Durations.parse(text)
	if duration is None :
		raise BadPattern(f"I don't understand `{discord.utils.escape_markdown(text)}`. Write it like `30m`, `2h` or `7 days`.")
	try :
		return max(now - duration, datetime.fromtimestamp(discord.utils.DISCORD_EPOCH / 1000, timezone.utc))
	except OverflowError :
		raise BadPattern("That's longer ago than Discord exists.") from None


class PurgeCommands(ModuleCog) :
	"""Delete many messages at once."""
	module = MODERATION

	def __init__(self, bot: Bot) :
		self.bot = bot

	# Who may use it depends on the channel that is purged, so refusal() checks it instead of require_scope().
	@app_commands.command(name="purge", description="Delete many messages at once; shows what it would delete first")
	@app_commands.describe(
		amount="How many messages to delete at most, from the newest back", channel="Where (default: here)",
		user="Only messages by this person", bots="Only messages by bots", text="Only messages with this text in them",
		regex="Only messages that match this regex", attachments="Only messages with files",
		links="Only messages with links", embeds="Only messages with embeds",
		newer_than="Only messages newer than this, such as 2h or 7 days",
		older_than="Only messages older than this, such as 30m or 14 days")
	@app_commands.guild_only()
	async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, Purge.MAX_MESSAGES],
	                channel: PostChannelOption | None = None, user: discord.User | None = None, bots: bool = False,
	                text: app_commands.Range[str, 1, 100] | None = None,
	                regex: app_commands.Range[str, 1, 100] | None = None, attachments: bool = False, links: bool = False,
	                embeds: bool = False, newer_than: Age | None = None, older_than: Age | None = None) :
		"""
		Deletes up to 1,000 messages. First you see how many messages it is about, with a few examples; nothing is deleted until you confirm. With more than one filter, only messages that fit all of them are deleted.

		- I look at the newest 5,000 messages at most. With `older_than`, I start looking at that point.
		- Messages older than 14 days are deleted one by one, about 15 per minute. If I'm restarted meanwhile, run the command again for the rest.
		- Pinned messages and the first message of a forum post are never deleted.
		- The moderation log shows who used it and how many messages were deleted, not what they said.

		**Permissions:**
		- Manage Messages, or a staff group that can delete many messages, in the channel itself; you also have to be able to read it
		- Me: View Channel, Read Message History and Manage Messages in the channel
		"""
		target = channel or interaction.channel
		now = datetime.now(timezone.utc)
		try :
			filters = Purge.Filters(
				user.id if user else None, bots, Trigger(MatchType.CONTAINS, text) if text else None,
				Trigger(MatchType.REGEX, regex) if regex else None, attachments, links, embeds,
				after=_moment(newer_than, now), before=_moment(older_than, now))
		except BadPattern as e :
			await say(interaction, str(e))
			return
		if filters.after and filters.before and filters.after >= filters.before :
			await say(interaction, "No message is that new and that old at once. `newer_than` has to be the longer time.")
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		if why := await Purge.refusal(interaction.user, target) :
			await say(interaction, why)
			return
		if missing := check_missing_channel_permissions(target, Purge.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=target, purpose="delete messages there")
			return
		try :
			found = await Purge.find(target, filters, amount)
		except discord.HTTPException as e :
			logging.info(f"/purge couldn't read a channel in {interaction.guild.id}: {e.status}")
			await say(interaction, "Discord didn't let me read that channel. Try again later.")
			return
		if not found.targets :
			looked = f" in the newest {Purge.SCAN} messages" if found.stopped_early else ""
			await say(interaction, f"I found nothing to delete{looked}. Pinned messages don't count.")
			return
		await interaction.followup.send(preview(found, target), ephemeral=True, allowed_mentions=SILENT,
		                                view=PurgeConfirm(interaction.user.id, target, found.targets, filters))


async def setup(bot: Bot) :
	await bot.add_cog(PurgeCommands(bot))
