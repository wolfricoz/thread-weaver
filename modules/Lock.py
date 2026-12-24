"""/lock and /unlock: make a channel read-only for a while. The work is done in classes/utility/ChannelLocks.py."""
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext.commands import Bot

from classes.automod import Engine
from classes.kernel.Modules import ModuleCog, UTILITY
from classes.kernel.StaffScopes import LOCK_CHANNELS, has_scope, require_scope
from classes.permissions.Overrides import with_inside
from classes.roles.RolePicks import say
from classes.safety.Lockdown import LockdownError
from classes.support import Durations
from classes.support.Transformers import AnyChannelOption
from classes.templating import fit
from classes.utility import ChannelLocks

MAX_MESSAGE = 1000
SHOWN = 5


async def target_for(interaction: discord.Interaction,
                     channel: discord.abc.GuildChannel | None) -> discord.abc.GuildChannel | None :
	"""The channel or category to lock: the one that was picked, or this one. None after saying why not: the member needs
	the scope there, and for a category in every channel in it."""
	target = channel or interaction.channel
	if not isinstance(target, discord.abc.GuildChannel) :
		await say(interaction, "A thread or forum post can't be locked with this. Use `/post lock` for a post, or pick a "
		                       "channel.")
		return None
	closed = [one for one in with_inside([target], True) if not has_scope(interaction.user, LOCK_CHANNELS, one)]
	if closed :
		names = ", ".join(one.mention for one in closed[:SHOWN]) + ("…" if len(closed) > SHOWN else "")
		await say(interaction, f"You can't lock or unlock {names}. Nothing was changed.")
		return None
	return target


async def message_problem(interaction: discord.Interaction, *texts: str | None) -> bool :
	"""Whether automod refuses a text that I would post for them. Says so."""
	for text in filter(None, texts) :
		if problem := await Engine.text_problem(interaction.user, text) :
			await say(interaction, f"I can't post that message: {problem[0].lower()}{problem[1 :]}")
			return True
	return False


class LockCommands(ModuleCog) :
	"""Make a channel read-only, and open it again."""
	module = UTILITY

	def __init__(self, bot: Bot) :
		self.bot = bot
		ChannelLocks.register(bot.get_guild)

	@app_commands.command(name="lock", description="Make a channel read-only, or every channel in a category")
	@app_commands.describe(channel="The channel or category (default: here)",
	                       duration="How long, such as 30m, 2h or 1d (default: until /unlock)",
	                       reason="For the log; members don't see it", message="A message to post in the channel")
	@app_commands.guild_only()
	@require_scope(LOCK_CHANNELS)
	async def lock(self, interaction: discord.Interaction, channel: AnyChannelOption | None = None,
	               duration: str | None = None, reason: app_commands.Range[str, 1, ChannelLocks.MAX_REASON] | None = None,
	               message: app_commands.Range[str, 1, MAX_MESSAGE] | None = None) :
		"""
		Members can still read, but not post, react, start threads or talk. Staff roles that the channel explicitly allows to post, and Administrators, can still do that. `/unlock` puts the permissions back exactly as they were.

		With `duration` it opens by itself, also when I was restarted in between. Lock a channel again to change how long it lasts. A channel in a locked category that was locked already stays locked for the longer of the two.

		To lock the whole server, use `/panic on`.

		**Permissions:**
		- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
		- Me: View Channel, Manage Channels and Manage Roles, and the permissions that I take away
		"""
		target = await target_for(interaction, channel)
		if target is None or await message_problem(interaction, message) :
			return
		until = None
		if duration :
			length = Durations.parse(duration)
			if length is None or not ChannelLocks.MIN_TIME <= length <= ChannelLocks.MAX_TIME :
				await say(interaction, "I don't understand that duration. Write it like `30m`, `2h` or `1d 12h`, for at most a year.")
				return
			until = datetime.now(timezone.utc) + length
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			text = await ChannelLocks.lock(interaction.guild, target, interaction.user.id, until=until, reason=reason or "",
			                               message=message or "")
		except LockdownError as refused :
			text = f"❌ {refused}"
		await say(interaction, fit(text))

	@app_commands.command(name="unlock", description="Open a locked channel, or every channel in a category")
	@app_commands.describe(channel="The channel or category (default: here)", message="A message to post in the channel")
	@app_commands.guild_only()
	@require_scope(LOCK_CHANNELS)
	async def unlock(self, interaction: discord.Interaction, channel: AnyChannelOption | None = None,
	                 message: app_commands.Range[str, 1, MAX_MESSAGE] | None = None) :
		"""
		Puts the permissions back exactly as they were before `/lock`, and cancels its timer. If panic mode or raid protection is on, the channel stays closed until that ends; I'll tell you.

		**Permissions:**
		- Manage Channels in the channel, or a staff group that can lock channels there. For a category: in every channel in it
		"""
		target = await target_for(interaction, channel)
		if target is None or await message_problem(interaction, message) :
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			text = await ChannelLocks.unlock(interaction.guild, target, interaction.user.id, message or "")
		except LockdownError as refused :
			text = f"❌ {refused}"
		await say(interaction, fit(text))


async def setup(bot: Bot) :
	await bot.add_cog(LockCommands(bot))
