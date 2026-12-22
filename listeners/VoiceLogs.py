"""Logs who joins, leaves and moves between voice channels (overhaul item 04-5).

Discord's audit log doesn't say which member a moderator moved or disconnected, so the entries don't either.
"""
import discord
from discord.ext.commands import Bot, Cog

from classes.kernel import Modules
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter


class VoiceLogs(Cog) :
	"""Logs voice channel joins, leaves and moves."""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_voice_state_update")
	async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) :
		"""Also called for mute, deafen, video and streaming, which aren't logged. An ignored channel counts as no
		channel, so a move out of one is logged as joining the other."""
		guild = member.guild
		if before.channel == after.channel or not Modules.is_enabled(guild.id, Modules.LOGGING) :
			return
		left, joined = (channel if channel and LogRouter.wants(guild, LogCategory.VOICE, channel=channel) else None
		                for channel in (before.channel, after.channel))
		if left and joined :
			entry = entries.voice_moved(member, left, joined)
		elif joined :
			entry = entries.voice_joined(member, joined)
		elif left :
			entry = entries.voice_left(member, left)
		else :
			return
		LogRouter.post(guild, LogCategory.VOICE, entry)


async def setup(bot: Bot) :
	await bot.add_cog(VoiceLogs(bot))
