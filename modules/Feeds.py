"""/feed: staff pick what is posted from elsewhere, and where. See classes/feeds/Feeds.py and Poller.py."""
import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import Refused, log_change, pages
from classes.feeds import Feeds, Poller, Posting
from classes.feeds.sources import SOURCES
from classes.kernel.Modules import FEEDS, ModuleCog
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import MANAGE_FEEDS, has_scope, require_scope
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import TextChannelOption
from database.database import Feeds as Row
from database.transactions.FeedTransactions import FeedTransactions

Message = app_commands.Range[str, 1, Feeds.MAX_MESSAGE]


async def _feeds(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's feeds, for staff who may change them."""
	if interaction.guild is None or not has_scope(interaction.user, MANAGE_FEEDS, interaction.channel) :
		return []
	choices = []
	for row in FeedTransactions().for_server(interaction.guild.id) :
		channel = interaction.guild.get_channel(row.channel_id)
		name = f"{row.name[:60]} → #{channel.name if channel else 'deleted channel'}"[:100]
		if current.lower() in name.lower() :
			choices.append(Choice(name=name, value=str(row.id)))
	return choices[:25]


@app_commands.guild_only()
class FeedCommands(ModuleCog, GroupCog, name="feed", description="Post new videos, streams, posts and articles") :
	"""Post new videos, streams, posts and articles from elsewhere in your channels."""
	module = FEEDS

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def _find(self, interaction: discord.Interaction, chosen: str) -> Row :
		"""The feed, if this member may change it in the channel it posts in."""
		row = Feeds.find(interaction.guild.id, chosen)
		channel = interaction.guild.get_channel(row.channel_id) or interaction.channel
		if not has_scope(interaction.user, MANAGE_FEEDS, channel) :
			raise Refused(f"You can't change feeds in {channel.mention}.")
		return row

	async def _can_post(self, interaction: discord.Interaction, channel: discord.TextChannel) -> bool :
		"""Whether this member may pick the channel and the bot can post there. Answers if not."""
		if not has_scope(interaction.user, MANAGE_FEEDS, channel) :
			await say(interaction, f"You can't set up feeds in {channel.mention}.")
			return False
		if missing := check_missing_channel_permissions(channel, Posting.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=channel, purpose="post new items of a feed")
			return False
		return True

	@app_commands.command(name="add", description="Post new items from a feed or channel elsewhere")
	@app_commands.describe(source="What kind of feed it is", link="Its link or handle", channel="Where new items are posted",
	                       role="A role to ping with every new item",
	                       message="Text with every new item, for example: {author} made {title}")
	@app_commands.choices(source=[Choice(name=source.label, value=source.name) for source in SOURCES.values()])
	@require_scope(MANAGE_FEEDS)
	async def add(self, interaction: discord.Interaction, source: Choice[str], link: app_commands.Range[str, 1, 2000],
	              channel: TextChannelOption, role: discord.Role | None = None, message: Message | None = None) :
		"""
		Posts everything new in a channel. What is already there is not posted.

		- **RSS / Atom:** the address of the feed, or of a website that has one.
		- **YouTube:** new videos of a channel. Give its link or `@handle`. Whoever runs the bot has to switch this on.
		- **Bluesky:** new posts of a profile, without replies and reposts. Give its link or handle.
		- **Twitch:** a post when a channel goes live. Give its link or name.

		Every item gets a card with its title, author and picture. `message` adds a text above it, with the placeholders `{title}`, `{link}`, `{author}`, `{server}` and `{member_count}`. With `{link}` in it, Discord shows its own preview of the page instead of the card.

		The role is the only thing a feed can ping. You can only pick a role that you can mention in that channel yourself.

		Free servers can have 5 feeds, checked every 15 minutes. Premium servers can have 50, checked every 5 minutes. When a feed can't be read 10 times in a row, or its channel is deleted, I pause it and tell you.

		**Permissions:**
		- Manage Server, or a staff group that can set up feeds
		- Me: View Channel, Send Messages and Embed Links in the channel
		"""
		if not await self._can_post(interaction, channel) :
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			row = await Feeds.add(interaction.user, source.value, link, channel, role, message)
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		self._log(interaction, row, f"added, posts in {channel.mention}")
		minutes = int(Poller.every(interaction.guild.id).total_seconds() // 60)
		await say(interaction, f"New items from **{Posting.plain(row.name)}** are posted in {channel.mention}. I check every "
		                       f"{minutes} minutes. See what it looks like with `/feed test`.{Feeds.ping_warning(channel, role)}")

	@app_commands.command(name="edit", description="Change where or how a feed is posted, or pause it")
	@app_commands.describe(feed="The feed", channel="Another channel", role="Another role to ping",
	                       message="Another text with every new item", paused="Pause the feed, or let it go on",
	                       clear="Take the role or the text off")
	@app_commands.choices(clear=[Choice(name="the role to ping", value="role"), Choice(name="the text", value="message")])
	@app_commands.autocomplete(feed=_feeds)
	@require_scope(MANAGE_FEEDS)
	async def edit(self, interaction: discord.Interaction, feed: str, channel: TextChannelOption | None = None,
	               role: discord.Role | None = None, message: Message | None = None, paused: bool | None = None,
	               clear: Choice[str] | None = None) :
		"""
		Changes what you fill in; the rest stays the same. The options are the same as for `/feed add`.

		Use `paused: False` to let a feed go on after I paused it. After more than a day, it starts with what is new from then on. To follow something else, add a new feed.

		**Permissions:**
		- Manage Server, or a staff group that can set up feeds
		"""
		try :
			row = await self._find(interaction, feed)
			if channel is not None and not await self._can_post(interaction, channel) :
				return
			new = Feeds.change(interaction.user, row, channel, role, message, paused, clear.value if clear else None)
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		self._log(interaction, new, "changed" if new.paused == row.paused else "paused" if new.paused else "goes on")
		place = interaction.guild.get_channel(new.channel_id)
		pinged = interaction.guild.get_role(new.role_id) if new.role_id else None
		await say(interaction, f"Changed:\n{Feeds.describe(interaction.guild, new, self._waits(new))}"
		                       f"{Feeds.ping_warning(place, pinged) if place else ''}")

	@app_commands.command(name="remove", description="Stop following a feed")
	@app_commands.describe(feed="The feed")
	@app_commands.autocomplete(feed=_feeds)
	@require_scope(MANAGE_FEEDS)
	async def remove(self, interaction: discord.Interaction, feed: str) :
		"""
		Deletes the feed. What was already posted stays. To stop for a while, use `/feed edit` with `paused: True`.

		**Permissions:**
		- Manage Server, or a staff group that can set up feeds
		"""
		try :
			row = await self._find(interaction, feed)
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		FeedTransactions().remove(row.id)
		self._log(interaction, row, None)
		await say(interaction, f"I no longer follow **{Posting.plain(row.name)}**.")

	@app_commands.command(name="list", description="List this server's feeds and how they are doing")
	@require_scope(MANAGE_FEEDS)
	async def list_feeds(self, interaction: discord.Interaction) :
		"""
		Lists every feed with its channel, the role it pings, and when it was last checked or why it isn't.

		When a server loses premium, its 5 oldest feeds go on and the others wait. Nothing is deleted.

		**Permissions:**
		- Manage Server, or a staff group that can set up feeds
		"""
		guild = interaction.guild
		rows = FeedTransactions().for_server(guild.id)
		if not rows :
			await say(interaction, "This server has no feeds. Add one with `/feed add`.")
			return
		waiting = Poller.over_limit(guild.id, rows)
		minutes = int(Poller.every(guild.id).total_seconds() // 60)
		lines = [f"Feeds ({len(rows)} of {Poller.limit(guild.id)}), checked every {minutes} minutes:",
		         *(Feeds.describe(guild, row, row.id in waiting) for row in rows)]
		for page in pages(lines) :
			await say(interaction, page)

	@app_commands.command(name="test", description="Post the newest item of a feed now, without a ping")
	@app_commands.describe(feed="The feed")
	@app_commands.autocomplete(feed=_feeds)
	@require_scope(MANAGE_FEEDS)
	async def test(self, interaction: discord.Interaction, feed: str) :
		"""
		Posts the newest item in the feed's channel, the way it would normally look. The role is shown, but not pinged. This also works for a paused feed, to see whether it can be read again.

		**Permissions:**
		- Manage Server, or a staff group that can set up feeds
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			row = await self._find(interaction, feed)
			if stop := Posting.problem(interaction.guild, row.channel_id) :
				raise Refused(f"I can't post this feed: {stop[1]}")
			item = await Feeds.newest(row)
			if item is None :
				raise Refused("The channel isn't live now, so there's nothing to post." if SOURCES[row.source].live else
				              "I can read this feed, but there's nothing in it.")
		except Refused as refused :
			await say(interaction, f"❌ {refused}")
			return
		post = {**Posting.build(interaction.guild, row, item), "allowed_mentions" : discord.AllowedMentions.none()}
		Queue().add(self._post_test(interaction, interaction.guild.get_channel(row.channel_id), post), priority=2)

	@staticmethod
	async def _post_test(interaction: discord.Interaction, channel: discord.TextChannel, post: dict) -> None :
		try :
			await channel.send(**post)
		except discord.HTTPException as e :
			await say(interaction, f"❌ Discord refused the post in {channel.mention}: {e.text or e.status}")
			return
		await say(interaction, f"Posted in {channel.mention}.")

	@staticmethod
	def _waits(row: Row) -> bool :
		return row.id in Poller.over_limit(row.server_id, FeedTransactions().for_server(row.server_id))

	@staticmethod
	def _log(interaction: discord.Interaction, row: Row, change: str | None) -> None :
		# Not the address: a private feed's address can hold a key.
		log_change(interaction, f"feed {row.name.replace('`', '')}", change)


async def setup(bot: Bot) :
	await bot.add_cog(FeedCommands(bot))
