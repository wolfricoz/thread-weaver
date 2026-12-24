"""/keepalive: staff pick the threads, or whole channels, that the bot keeps open."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog, GroupCog
from discord_py_utilities.messages import send_response

from classes.discordcontrollers.forum import KeepAlive
from classes.kernel.Modules import FORUMS, ModuleCog
from classes.support.Transformers import KeepAliveOption
from database.transactions.KeepAliveTransactions import KeepAliveTransactions

PAGE = 1900


class KeepAliveCommands(ModuleCog, GroupCog, name="keepalive", description="Keep threads from being archived") :
	"""Keep threads, or every thread in a channel, from being archived."""
	module = FORUMS

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def _target(self, interaction: discord.Interaction, target) :
		target = target or interaction.channel
		if isinstance(target, (discord.Thread, discord.ForumChannel, discord.TextChannel)) :
			return target
		await send_response(interaction, "Pick a thread or a channel, or use this inside a thread.", ephemeral=True)
		return None

	@app_commands.command(name="add", description="Keep a thread, or every thread in a channel, open")
	@app_commands.describe(target="A thread, or a channel or forum for all its threads (default: here)")
	@app_commands.checks.has_permissions(manage_threads=True)
	async def add(self, interaction: discord.Interaction, target: KeepAliveOption | None = None) :
		"""
		Keeps a thread open: when Discord archives it, the bot opens it again. With a channel or forum, this goes for
		every thread in it. Closing a kept-alive thread by hand also opens it again, so remove it here first. Solved posts
		and posts closed with the bot stay closed. The forum clean-up settings still apply.

		Free servers can keep 25 threads open; premium servers have no limit.

		Permissions:
		- Manage threads
		"""
		target = await self._target(interaction, target)
		if target is None :
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		is_channel = not isinstance(target, discord.Thread)
		kept = KeepAlive.Kept(interaction.guild.id)
		if target.id in (kept.channels if is_channel else kept.threads) :
			await interaction.followup.send(f"{target.mention} is already kept alive.", ephemeral=True)
			return
		if not is_channel and KeepAlive.stays_closed(target.id) :
			await interaction.followup.send("This post is solved or closed. Reopen it first.", ephemeral=True)
			return
		extra = sum(t.id not in kept.threads for t in target.threads) if is_channel else 1
		if not is_channel and target.parent_id in kept.channels :
			await interaction.followup.send(f"Every thread in <#{target.parent_id}> is already kept alive.", ephemeral=True)
			return
		if KeepAlive.over_limit(interaction.guild, extra) :
			await interaction.followup.send(
				f"Free servers can keep {KeepAlive.FREE_LIMIT} threads open. "
				f"{KeepAlive.used(interaction.guild, kept)} are in use and this would add {extra}. "
				f"Premium has no limit.", ephemeral=True)
			return
		KeepAliveTransactions().add(target.id, interaction.guild.id, is_channel, interaction.user.id)
		if not is_channel and target.archived :
			await KeepAlive.open_again(target, KeepAlive.Kept(interaction.guild.id))
		await interaction.followup.send(f"Threads in {target.mention} now stay open." if is_channel
		                                else f"{target.mention} now stays open.", ephemeral=True)

	@app_commands.command(name="remove", description="Stop keeping a thread or channel open")
	@app_commands.describe(target="The thread or channel (default: here)", target_id="Its ID, if it no longer shows up")
	@app_commands.checks.has_permissions(manage_threads=True)
	async def remove(self, interaction: discord.Interaction, target: KeepAliveOption | None = None,
	                 target_id: str | None = None) :
		"""
		Discord archives the thread again after its normal quiet time.

		Permissions:
		- Manage threads
		"""
		if target_id is not None :
			chosen = int(target_id) if target_id.strip().isdigit() else 0
		else :
			target = await self._target(interaction, target)
			if target is None :
				return
			chosen = target.id
		mine = {entry.target_id for entry in KeepAliveTransactions().for_server(interaction.guild.id)}
		removed = chosen in mine and KeepAliveTransactions().remove(chosen)
		await send_response(interaction, f"<#{chosen}> is no longer kept alive." if removed else
		"That isn't on this server's keep-alive list.", ephemeral=True)

	@app_commands.command(name="list", description="List what is kept open")
	@app_commands.checks.has_permissions(manage_threads=True)
	async def list(self, interaction: discord.Interaction) :
		"""
		Lists the kept-alive threads and channels.

		Permissions:
		- Manage threads
		"""
		kept = KeepAlive.Kept(interaction.guild.id)
		if not kept.entries :
			await send_response(interaction, "Nothing is kept alive on this server.", ephemeral=True)
			return
		pages = ["Kept open:"]
		for entry in kept.entries :
			line = f"- <#{entry.target_id}> (`{entry.target_id}`){', every thread' if entry.is_channel else ''}"
			if len(pages[-1]) + len(line) > PAGE :
				pages.append(line)
			else :
				pages[-1] += f"\n{line}"
		await send_response(interaction, pages[0], ephemeral=True)
		for page in pages[1 :] :
			await interaction.followup.send(page, ephemeral=True)

	@Cog.listener("on_guild_channel_delete")
	async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) :
		KeepAliveTransactions().remove(channel.id)


async def setup(bot: Bot) :
	await bot.add_cog(KeepAliveCommands(bot))
