"""/suggestion: staff pick the forum for suggestions and decide on them. See classes/engagement/Suggestions.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.automation.common import log_change
from classes.engagement import Suggestions
from classes.engagement.Suggestions import SuggestionError
from classes.kernel import StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import ENGAGEMENT, ModuleCog
from classes.roles.RolePicks import say
from classes.support.PermissionNotice import PermissionNotice
from classes.support.Transformers import ForumOption, ThreadOption
from data.enums.Suggestions import SuggestionStatus
from resources.configs.ConfigMapping import ConfigMapping
from views.buttons.ConfirmButtons import ConfirmButtons

MANAGE, DECIDE = StaffScopes.MANAGE_ENGAGEMENT, StaffScopes.DECIDE_SUGGESTIONS
MAX_FORUM_TAGS = 20  # Discord's limit
Reason = app_commands.Range[str, 1, Suggestions.MAX_REASON]


@app_commands.guild_only()
class SuggestionCommands(ModuleCog, GroupCog, name="suggestion", description="Suggestions that members vote on") :
	"""Pick a forum where members vote on every post, and decide on the suggestions."""
	module = ENGAGEMENT

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="setup", description="Pick the forum where members make and vote on suggestions")
	@app_commands.describe(forum="Every new post in this forum becomes a suggestion")
	@StaffScopes.require_scope(MANAGE)
	async def setup_forum(self, interaction: discord.Interaction, forum: ForumOption) :
		"""
		Every new post in this forum gets a message with ✅ and ❌ buttons, and the tag *Pending*. Members have one vote and can change it. Posts that are already there stay as they are, but you can decide on them.

		I offer to create the tags *Pending*, *Approved*, *Denied* and *Implemented* if the forum doesn't have them. A server has one suggestions forum; picking another one replaces it.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		- Me: View Channel, Send Messages in Threads, Read Message History and Manage Threads in the forum, and Manage
		  Channels to create the tags
		"""
		if not StaffScopes.has_scope(interaction.user, MANAGE, forum) :
			await say(interaction, f"You can't set up suggestions in {forum.mention}.")
			return
		if ConfigData().is_ignored(forum) :
			await say(interaction, f"I ignore {forum.mention}. Take it off the list with `/config ignore` first.")
			return
		if missing := check_missing_channel_permissions(forum, Suggestions.PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, channel=forum, purpose="run a suggestions forum")
			return
		ConfigData().add_key(interaction.guild.id, ConfigMapping.SUGGESTION_FORUM, str(forum.id), overwrite=True)
		log_change(interaction, ConfigMapping.SUGGESTION_FORUM, forum.mention)
		await say(interaction, f"New posts in {forum.mention} are suggestions now. Decide on them with "
		                       f"`/suggestion approve`, `/suggestion deny` and `/suggestion implement`.")
		if Suggestions.missing_tags(forum) :
			await self._offer_tags(interaction, forum)

	@staticmethod
	async def _offer_tags(interaction: discord.Interaction, forum: discord.ForumChannel) -> None :
		names = ", ".join(f"**{status.label}**" for status in Suggestions.missing_tags(forum))
		buttons = ConfirmButtons("Creating the tags.")
		buttons.user_id, buttons.timeout = interaction.user.id, 600
		await interaction.followup.send(f"{forum.mention} doesn't have these tags yet: {names}. Shall I create them?",
		                                view=buttons, ephemeral=True)
		await buttons.wait()
		if not buttons.result :
			return
		forum = interaction.guild.get_channel(forum.id) or forum  # the tags can have changed since
		missing = Suggestions.missing_tags(forum)
		if len(forum.available_tags) + len(missing) > MAX_FORUM_TAGS :
			await say(interaction, f"A forum can have {MAX_FORUM_TAGS} tags, so they don't fit. Remove some first.")
			return
		try :
			for status in missing :
				await forum.create_tag(name=status.label, emoji=discord.PartialEmoji(name=status.emoji), moderated=True,
				                       reason=f"Suggestions, set up by {interaction.user}")
		except discord.Forbidden :
			await say(interaction, f"I need Manage Channels in {forum.mention} to create the tags.")
		except discord.HTTPException as e :
			await say(interaction, f"Discord refused a tag: {e.text or e.status}")
		else :
			await say(interaction, "The tags are there. Only staff can put them on posts.")

	@app_commands.command(name="stop", description="Stop turning new posts into suggestions")
	@StaffScopes.require_scope(MANAGE)
	async def stop(self, interaction: discord.Interaction) :
		"""
		New posts are ordinary posts again. Suggestions that are already there keep their votes, and you can still decide on them.

		**Permissions:**
		- Manage Server, or a staff group that can set up counting, suggestions and the starboard
		"""
		forum = Suggestions.forum_id(interaction.guild.id)
		if forum is None :
			await say(interaction, "There is no suggestions forum.")
			return
		if not StaffScopes.has_scope(interaction.user, MANAGE, interaction.guild.get_channel(forum) or interaction.channel) :
			await say(interaction, f"You can't change <#{forum}>.")
			return
		ConfigData().remove_key(interaction.guild.id, ConfigMapping.SUGGESTION_FORUM)
		log_change(interaction, ConfigMapping.SUGGESTION_FORUM, None)
		await say(interaction, f"New posts in <#{forum}> are no longer suggestions.")

	async def _decide(self, interaction: discord.Interaction, status: SuggestionStatus, reason: str,
	                  post: discord.Thread | None) -> None :
		thread = post or interaction.channel
		if not isinstance(thread, discord.Thread) or not isinstance(thread.parent, discord.ForumChannel) :
			await say(interaction, "Use this in a suggestion, or pick one with `post`.")
			return
		if not StaffScopes.has_scope(interaction.user, DECIDE, thread) :
			await say(interaction, "You can't decide on suggestions there.")
			return
		await interaction.response.defer(ephemeral=True, thinking=True)
		try :
			notes = await Suggestions.decide(thread, status, interaction.user, reason)
		except SuggestionError as refused :
			await say(interaction, str(refused))
			return
		await say(interaction, "\n".join([f"{thread.mention} is now **{status.label}**.", *(f"⚠️ {n}" for n in notes)]))

	@app_commands.command(name="approve", description="Approve a suggestion")
	@app_commands.describe(reason="Why; posted in the suggestion and sent to its author",
	                       post="The suggestion (default: the post you're in)")
	@StaffScopes.require_scope(DECIDE)
	async def approve(self, interaction: discord.Interaction, reason: Reason, post: ThreadOption | None = None) :
		"""
		Gives the post the tag *Approved*, posts the reason in it, closes the voting and tells the author in a DM.

		**Permissions:**
		- Manage Messages or Manage Server, or a staff group that can decide on suggestions
		"""
		await self._decide(interaction, SuggestionStatus.APPROVED, reason, post)

	@app_commands.command(name="deny", description="Deny a suggestion")
	@app_commands.describe(reason="Why; posted in the suggestion and sent to its author",
	                       post="The suggestion (default: the post you're in)")
	@StaffScopes.require_scope(DECIDE)
	async def deny(self, interaction: discord.Interaction, reason: Reason, post: ThreadOption | None = None) :
		"""
		Gives the post the tag *Denied*, posts the reason in it, closes the voting and tells the author in a DM.

		**Permissions:**
		- Manage Messages or Manage Server, or a staff group that can decide on suggestions
		"""
		await self._decide(interaction, SuggestionStatus.DENIED, reason, post)

	@app_commands.command(name="implement", description="Mark a suggestion as implemented")
	@app_commands.describe(reason="What was done; posted in the suggestion and sent to its author",
	                       post="The suggestion (default: the post you're in)")
	@StaffScopes.require_scope(DECIDE)
	async def implement(self, interaction: discord.Interaction, reason: Reason, post: ThreadOption | None = None) :
		"""
		Gives the post the tag *Implemented*, posts the reason in it, closes the voting and tells the author in a DM.

		**Permissions:**
		- Manage Messages or Manage Server, or a staff group that can decide on suggestions
		"""
		await self._decide(interaction, SuggestionStatus.IMPLEMENTED, reason, post)


async def setup(bot: Bot) :
	await bot.add_cog(SuggestionCommands(bot))
