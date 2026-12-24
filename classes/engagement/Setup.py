"""Setting up counting channels, the suggestions forum and the starboard (section 08): the write path of `/counting`,
`/suggestion`, `/starboard` and the dashboard (runbook item 11-3).

Each takes the staff member who asks (`by`), checks that their staff group works in the channel, and raises Refused with
the reason when it can't be done. Every change is logged. The caller checks the "engagement.manage" scope.
"""
import discord

from classes.automation.common import Refused, log_change_by
from classes.engagement import Counting, Starboard, Suggestions
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import MANAGE_ENGAGEMENT, has_scope
from classes.roles.RolePanels import PanelError, clean_emoji
from classes.support.Refusals import need
from database.database import CountingChannels
from database.transactions.CountingTransactions import CountingTransactions
from resources.configs.ConfigMapping import ConfigMapping

MAX_FORUM_TAGS = 20  # Discord's limit
STARBOARD_KEYS = (ConfigMapping.STARBOARD_CHANNEL, ConfigMapping.STARBOARD_THRESHOLD, ConfigMapping.STARBOARD_EMOJI)


def _may(by: discord.Member, channel, refusal: str) -> None :
	if not has_scope(by, MANAGE_ENGAGEMENT, channel) :
		raise Refused(refusal)


# == Counting ==

def counting_row(by: discord.Member, channel_id: int) -> CountingChannels :
	"""The counting channel, for a staff member who may change it."""
	_may(by, by.guild.get_channel(channel_id), f"You can't change the count in <#{channel_id}>.")
	row = CountingTransactions().get(channel_id)
	if row is None or row.server_id != by.guild.id :
		raise Refused(f"Nobody counts in <#{channel_id}>. Set it up with `/counting setup`.")
	return row


def _check_role(by: discord.Member, role: discord.Role | None) -> None :
	if role is not None and not role.is_default() and (why := Counting.role_refusal(by, role)) :
		raise Refused(why)


async def _announce(channel: discord.TextChannel, text: str) -> None :
	await channel.send(text, allowed_mentions=Counting.SILENT)


def start_counting(by: discord.Member, channel: discord.TextChannel, mode: str,
                   role: discord.Role | None = None) -> CountingChannels :
	"""Makes it a counting channel. `role` is for whoever ruins the count."""
	_may(by, channel, f"You can't set up counting in {channel.mention}.")
	need(channel, Counting.PERMISSIONS, "run a counting channel")
	_check_role(by, role)
	role_id = role.id if role and not role.is_default() else None
	if not CountingTransactions().add(channel.id, by.guild.id, mode, role_id) :
		raise Refused(f"Members already count in {channel.mention}. Change it with `/counting settings`.")
	Counting.forget()
	Queue().add(_announce(channel, "🔢 This is a counting channel now. Count up one number at a time, and never twice "
	                               "in a row. Start at **1**."), priority=2)
	log_change_by(by.guild, by, "counting", f"set up in {channel.mention}")
	return CountingTransactions().get(channel.id)


def change_counting(by: discord.Member, row: CountingChannels, mode: str | None = None,
                    role: discord.Role | None = None) -> CountingChannels :
	"""Changes what is given; @everyone as the role means none. The count itself stays."""
	_check_role(by, role)
	changes = {}
	if mode :
		changes["mode"] = mode
	if role :
		changes["ruined_role_id"] = None if role.is_default() else role.id
	if not changes :
		return row
	CountingTransactions().set(row.channel_id, **changes)
	log_change_by(by.guild, by, "counting", f"changed in <#{row.channel_id}>")
	return CountingTransactions().get(row.channel_id)


def set_count(by: discord.Member, row: CountingChannels, number: int) -> None :
	"""Members go on with the next number. The high score stays."""
	CountingTransactions().set(row.channel_id, current=number, last_counter_id=None, last_message_id=None)
	if (channel := by.guild.get_channel(row.channel_id)) is not None :
		Queue().add(_announce(channel, f"🔢 Staff set the count to {number}. The next number is **{number + 1}**."), priority=2)
	log_change_by(by.guild, by, "counting", f"set to {number} in <#{row.channel_id}>, was {row.current}")


def stop_counting(by: discord.Member, row: CountingChannels) -> None :
	"""An ordinary channel again. The count and the high score are deleted."""
	CountingTransactions().remove(row.channel_id)
	Counting.forget()
	log_change_by(by.guild, by, "counting", f"stopped in <#{row.channel_id}>")


# == Suggestions ==

def set_suggestions(by: discord.Member, forum: discord.ForumChannel) -> None :
	"""New posts in this forum become suggestions."""
	_may(by, forum, f"You can't set up suggestions in {forum.mention}.")
	if ConfigData().is_ignored(forum) :
		raise Refused(f"I ignore {forum.mention}. Take it off the list with `/config ignore` first.")
	need(forum, Suggestions.PERMISSIONS, "run a suggestions forum")
	ConfigData().add_key(by.guild.id, ConfigMapping.SUGGESTION_FORUM, str(forum.id), overwrite=True)
	log_change_by(by.guild, by, ConfigMapping.SUGGESTION_FORUM, forum.mention)


async def create_suggestion_tags(by: discord.Member, forum: discord.ForumChannel) -> None :
	"""Makes the tags for the state of a suggestion that the forum doesn't have yet."""
	missing = Suggestions.missing_tags(forum)
	if len(forum.available_tags) + len(missing) > MAX_FORUM_TAGS :
		raise Refused(f"A forum can have {MAX_FORUM_TAGS} tags, so they don't fit. Remove some first.")
	try :
		for status in missing :
			await forum.create_tag(name=status.label, emoji=discord.PartialEmoji(name=status.emoji), moderated=True,
			                       reason=f"Suggestions, set up by {by}")
	except discord.Forbidden :
		raise Refused(f"I need Manage Channels in {forum.mention} to create the tags.") from None
	except discord.HTTPException as e :
		raise Refused(f"Discord refused a tag: {e.text or e.status}") from None


def check_suggestions(by: discord.Member, here=None) -> int :
	"""The suggestions forum's ID, for a staff member who may change it. `here` counts if the forum was deleted."""
	forum = Suggestions.forum_id(by.guild.id)
	if forum is None :
		raise Refused("There is no suggestions forum.")
	_may(by, by.guild.get_channel(forum) or here, f"You can't change <#{forum}>.")
	return forum


def stop_suggestions(by: discord.Member, here=None) -> int :
	"""New posts are ordinary posts again. Returns the forum's ID."""
	forum = check_suggestions(by, here)
	ConfigData().remove_key(by.guild.id, ConfigMapping.SUGGESTION_FORUM)
	log_change_by(by.guild, by, ConfigMapping.SUGGESTION_FORUM, None)
	return forum


# == Starboard ==

def set_starboard(by: discord.Member, channel: discord.TextChannel, stars: int | None = None,
                  emoji: str | None = None) -> None :
	"""Picks the starboard. Without stars or an emoji, those stay as they are."""
	_may(by, channel, f"You can't set up a starboard in {channel.mention}.")
	need(channel, Starboard.PERMISSIONS, "fill the starboard")
	changes = {ConfigMapping.STARBOARD_CHANNEL : str(channel.id)}
	if stars :
		changes[ConfigMapping.STARBOARD_THRESHOLD] = str(stars)
	if emoji :
		try :
			changes[ConfigMapping.STARBOARD_EMOJI] = clean_emoji(by.guild, emoji)
		except PanelError as refused :
			raise Refused(str(refused)) from None
	for key, value in changes.items() :
		ConfigData().add_key(by.guild.id, key, value, overwrite=True)
		log_change_by(by.guild, by, key, channel.mention if key == ConfigMapping.STARBOARD_CHANNEL else value)


def stop_starboard(by: discord.Member, here=None) -> None :
	"""Nothing new is copied; the copies stay. `here` counts if the starboard was deleted."""
	now = Starboard.stored(by.guild.id)
	if now is None :
		raise Refused("There is no starboard.")
	board = by.guild.get_channel(now.channel_id) or here
	_may(by, board, f"You can't change the starboard in {getattr(board, 'mention', f'<#{now.channel_id}>')}.")
	for key in STARBOARD_KEYS :
		ConfigData().remove_key(by.guild.id, key)
	log_change_by(by.guild, by, ConfigMapping.STARBOARD_CHANNEL, None)
