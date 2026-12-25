"""Counting channels, the suggestions forum and the starboard for the dashboard (runbook item 11-3): what `/counting`,
`/suggestion setup` and `/starboard` set up, through classes/engagement/Setup.py.

Only the settings: who counted, voted or was starred has no route. Deciding on suggestions stays in Discord.
"""
from enum import StrEnum
from typing import Annotated

import discord
from pydantic import Field

from api.helpers.setup import Body, FORUM, Id, MAX_ID, asks, channel_of, not_found, role_of, setup_router, text_id
from classes.engagement import Counting, Setup, Starboard, Suggestions
from classes.kernel.Modules import ENGAGEMENT
from classes.kernel.StaffScopes import MANAGE_ENGAGEMENT
from database.database import CountingChannels
from database.transactions.CountingTransactions import CountingTransactions, RESET

router = setup_router()

Mode = StrEnum("Mode", {name.upper() : name for name in Counting.MODES})


class CountingChanges(Body) :
	"""What to change; anything left out stays. A role of null: whoever ruins the count gets none."""
	mode: Mode | None = None
	ruined_role_id: Id | None = None
	# The number the count is at; members go on with the next one.
	count: Annotated[int, Field(ge=0, le=Counting.MAX_NUMBER)] | None = None


class NewCounting(Body) :
	"""A new counting channel."""
	channel_id: Id
	mode: Mode = Mode(RESET)
	ruined_role_id: Id | None = None


class SuggestionForum(Body) :
	"""The forum whose new posts become suggestions."""
	forum_id: Id


class StarboardSettings(Body) :
	"""The starboard. The number of stars and the emoji stay as they are when they're left out."""
	channel_id: Id
	stars: Annotated[int, Field(ge=1, le=Starboard.MAX_STARS)] | None = None
	emoji: Annotated[str, Field(min_length=1, max_length=100)] | None = None


def counting_data(row: CountingChannels) -> dict :
	return {"channel_id" : str(row.channel_id), "mode" : row.mode, "ruined_role_id" : text_id(row.ruined_role_id),
	        "count"      : row.current, "high_score" : row.high_score}


def suggestion_data(guild: discord.Guild) -> dict :
	forum_id = Suggestions.forum_id(guild.id)
	forum = guild.get_channel(forum_id or 0)
	return {"forum_id"     : text_id(forum_id),
	        "missing_tags" : [status.label for status in Suggestions.missing_tags(forum)] if isinstance(forum, FORUM) else []}


def starboard_data(guild: discord.Guild) -> dict :
	found = Starboard.stored(guild.id) or Starboard.Settings(0, Starboard.DEFAULT_STARS, Starboard.DEFAULT_EMOJI)
	return {"channel_id" : text_id(found.channel_id or None), "stars" : found.stars, "emoji" : found.emoji}


def require_counting(by: discord.Member, channelid: int) -> CountingChannels :
	"""One of the server's counting channels, that this member may change."""
	row = CountingTransactions().get(channelid) if channelid <= MAX_ID else None
	if row is None or row.server_id != by.guild.id :
		raise not_found("Counting channel")
	return Setup.counting_row(by, channelid)


@router.get("/engagement/{guildid}")
async def get_engagement(guildid: int, by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""The counting channels, the suggestions forum and the starboard."""
	return {
		"counting"    : [counting_data(row) for row in CountingTransactions().for_server(guildid)],
		"modes"       : Counting.MODES,
		"suggestions" : suggestion_data(by.guild),
		"starboard"   : starboard_data(by.guild),
		"limits"      : {"count" : Counting.MAX_NUMBER, "stars" : Starboard.MAX_STARS},
	}


@router.post("/engagement/{guildid}/counting", status_code=201)
async def start_counting(guildid: int, new: NewCounting, by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Makes a channel a counting channel. The bot explains it there."""
	channel, role = channel_of(by.guild, new.channel_id), role_of(by.guild, new.ruined_role_id)
	return counting_data(Setup.start_counting(by, channel, new.mode.value, role))


@router.put("/engagement/{guildid}/counting/{channelid}")
async def change_counting(guildid: int, channelid: int, changes: CountingChanges,
                          by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Changes how a counting channel works, or sets the count."""
	row, role = require_counting(by, channelid), role_of(by.guild, changes.ruined_role_id)
	if role is None and "ruined_role_id" in changes.given() :
		role = by.guild.default_role
	row = Setup.change_counting(by, row, changes.mode and changes.mode.value, role)
	if changes.count is not None :
		Setup.set_count(by, row, changes.count)
	return counting_data(CountingTransactions().get(channelid) or row)


@router.delete("/engagement/{guildid}/counting/{channelid}")
async def stop_counting(guildid: int, channelid: int, by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Makes it an ordinary channel again. The count and the high score are deleted."""
	Setup.stop_counting(by, require_counting(by, channelid))
	return {"message" : "Members no longer count there"}


@router.put("/engagement/{guildid}/suggestions")
async def set_suggestions(guildid: int, change: SuggestionForum,
                          by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Picks the suggestions forum. `missing_tags` are the tags it needs and doesn't have yet."""
	Setup.set_suggestions(by, channel_of(by.guild, change.forum_id, FORUM))
	return suggestion_data(by.guild)


@router.post("/engagement/{guildid}/suggestions/tags", status_code=201)
async def create_suggestion_tags(guildid: int, by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Makes the missing tags in the suggestions forum."""
	await Setup.create_suggestion_tags(by, channel_of(by.guild, Setup.check_suggestions(by), FORUM))
	return suggestion_data(by.guild)


@router.delete("/engagement/{guildid}/suggestions")
async def stop_suggestions(guildid: int, by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""New posts are ordinary posts again. Suggestions that are there keep their votes."""
	Setup.stop_suggestions(by)
	return suggestion_data(by.guild)


@router.put("/engagement/{guildid}/starboard")
async def set_starboard(guildid: int, settings: StarboardSettings,
                        by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Picks the starboard, and when a message gets there."""
	Setup.set_starboard(by, channel_of(by.guild, settings.channel_id), settings.stars, settings.emoji)
	return starboard_data(by.guild)


@router.delete("/engagement/{guildid}/starboard")
async def stop_starboard(guildid: int, by: discord.Member = asks(ENGAGEMENT, scope=MANAGE_ENGAGEMENT)) :
	"""Stops copying starred messages. The copies stay."""
	Setup.stop_starboard(by)
	return starboard_data(by.guild)
