"""Autoresponders and tags for the dashboard (runbook item 11-3): what `/autoresponder` and `/tags` do, through
classes/automation/Autoresponders.py and Tags.py. Saved embeds have their own routes (api/embeds.py).

An answer is a text, a saved embed of the same server, or both. In a change the answer is replaced as a whole, so send both.
A staff group that is limited to channels can only manage autoresponders that work in those channels.
"""
from typing import Annotated

import discord
from pydantic import Field, StrictBool

from api.embeds import require_embed
from api.helpers.setup import Body, Id, MAX_ID, MESSAGES, asks, channel_of, log, not_found, role_of, setup_router, text_id, \
	text_ids
from classes.automation import Autoresponders, Tags
from classes.automation.Actions import Reply
from classes.automation.Autoresponders import DEFAULT_COOLDOWN, FREE_LIMIT, MAX_COOLDOWN, MAX_LIMITS, MIN_COOLDOWN
from classes.automation.Triggers import MatchType
from classes.automation.context import MESSAGE_PLACEHOLDERS
from classes.kernel.AccessControl import AccessControl
from classes.kernel.Modules import AUTOMATION
from classes.kernel.StaffScopes import MANAGE_AUTORESPONDERS, MANAGE_TAGS
from database.database import Autoresponders as AutoresponderRow, Tags as TagRow
from database.transactions.AutoresponderTransactions import AutoresponderTransactions
from database.transactions.TagTransactions import TagTransactions
from resources.configs.Limits import DISCORD_MESSAGE_LIMIT

router = setup_router()

Ids = Annotated[list[Id], Field(max_length=MAX_LIMITS)]
Cooldown = Annotated[int, Field(ge=MIN_COOLDOWN, le=MAX_COOLDOWN)]
Name = Annotated[str, Field(min_length=1, max_length=50)]


class Answer(Body) :
	"""What the bot posts: a text, a saved embed, or both."""
	text: Annotated[str, Field(max_length=DISCORD_MESSAGE_LIMIT)] | None = None
	embed_id: Id | None = None


class NewTag(Body) :
	"""A new tag."""
	name: Name
	answer: Answer


class TagChange(Body) :
	"""The tag's new answer."""
	answer: Answer


class NewAutoresponder(Body) :
	"""A new autoresponder. Without channels or roles it works everywhere, for everyone."""
	name: Name
	match: MatchType
	pattern: str
	answer: Answer
	channel_ids: Ids = []
	role_ids: Ids = []
	# Seconds between two answers.
	cooldown: Cooldown = DEFAULT_COOLDOWN
	enabled: StrictBool = True


class AutoresponderChanges(Body) :
	"""What to change; anything left out stays."""
	match: MatchType | None = None
	pattern: str | None = None
	answer: Answer | None = None
	channel_ids: Ids | None = None
	role_ids: Ids | None = None
	cooldown: Cooldown | None = None
	enabled: StrictBool | None = None


def reply(guild: discord.Guild, answer: Answer | None) -> Reply | None :
	if answer is None :
		return None
	if answer.embed_id is not None :
		require_embed(guild.id, answer.embed_id)
	return Reply((answer.text or "").strip() or None, answer.embed_id)


# == Autoresponders ==

def autoresponder_data(row: AutoresponderRow) -> dict :
	return {"id"          : str(row.id), "name" : row.name, "match" : row.match_type, "pattern" : row.pattern,
	        "answer"      : {"text" : row.reply, "embed_id" : text_id(row.embed_id)},
	        "channel_ids" : text_ids(row.channel_ids), "role_ids" : text_ids(row.role_ids), "cooldown" : row.cooldown,
	        "enabled"     : row.enabled}


def limits(guild: discord.Guild, wanted: NewAutoresponder | AutoresponderChanges) -> dict :
	"""The chosen channels and roles, all of this server; None for what wasn't sent."""
	channels, roles = wanted.channel_ids, wanted.role_ids
	return {"channels" : None if channels is None else sorted({channel_of(guild, i, MESSAGES).id for i in channels}),
	        "roles"    : None if roles is None else sorted({role_of(guild, i).id for i in roles})}


def require_autoresponder(by: discord.Member, autoresponderid: int) -> AutoresponderRow :
	"""One of this server, that this member may manage."""
	row = next((row for row in AutoresponderTransactions().for_server(by.guild.id) if row.id == autoresponderid), None)
	if row is None :
		raise not_found("Autoresponder")
	Autoresponders.check_channels(by, row.channel_ids)
	return row


@router.get("/automation/{guildid}/autoresponders")
async def list_autoresponders(guildid: int, by: discord.Member = asks(AUTOMATION, scope=MANAGE_AUTORESPONDERS)) :
	"""The autoresponders in the order they are tried."""
	rows, premium = AutoresponderTransactions().for_server(guildid), AccessControl().is_premium(guildid)
	return {
		# Over the free limit, the newest ones wait until the server has premium.
		"autoresponders" : [autoresponder_data(row) | {"waiting" : place >= FREE_LIMIT and not premium}
		                    for place, row in enumerate(rows)],
		"matches"        : [str(match) for match in MatchType],
		"placeholders"   : MESSAGE_PLACEHOLDERS,
		"limits"         : {"free"     : FREE_LIMIT, "channels" : MAX_LIMITS, "roles" : MAX_LIMITS, "text" : DISCORD_MESSAGE_LIMIT,
		                    "cooldown" : [MIN_COOLDOWN, MAX_COOLDOWN]},
	}


@router.post("/automation/{guildid}/autoresponders", status_code=201)
async def add_autoresponder(guildid: int, new: NewAutoresponder,
                            by: discord.Member = asks(AUTOMATION, scope=MANAGE_AUTORESPONDERS)) :
	"""Makes an autoresponder."""
	where = limits(by.guild, new)
	Autoresponders.check_channels(by, where["channels"])
	row = Autoresponders.add(by.guild, new.name, new.match, new.pattern, reply(by.guild, new.answer), **where,
	                         cooldown=new.cooldown)
	if not new.enabled :
		row = Autoresponders.change(by.guild, row.name, enabled=False)
	log(by, f"autoresponder {row.name}", "added")
	return autoresponder_data(row)


@router.put("/automation/{guildid}/autoresponders/{autoresponderid}")
async def change_autoresponder(guildid: int, autoresponderid: int, changes: AutoresponderChanges,
                               by: discord.Member = asks(AUTOMATION, scope=MANAGE_AUTORESPONDERS)) :
	"""Changes an autoresponder, or switches it off or on."""
	row, where = require_autoresponder(by, autoresponderid), limits(by.guild, changes)
	if where["channels"] is not None :
		Autoresponders.check_channels(by, where["channels"])
	row = Autoresponders.change(by.guild, row.name, match_type=changes.match, pattern=changes.pattern,
	                            reply=reply(by.guild, changes.answer), **where, cooldown=changes.cooldown,
	                            enabled=changes.enabled)
	log(by, f"autoresponder {row.name}", "changed")
	return autoresponder_data(row)


@router.delete("/automation/{guildid}/autoresponders/{autoresponderid}")
async def remove_autoresponder(guildid: int, autoresponderid: int,
                               by: discord.Member = asks(AUTOMATION, scope=MANAGE_AUTORESPONDERS)) :
	"""Removes an autoresponder for good."""
	row = require_autoresponder(by, autoresponderid)
	Autoresponders.remove(guildid, row.name)
	log(by, f"autoresponder {row.name}", None)
	return {"message" : f"Autoresponder {row.name} removed"}


# == Tags ==

def tag_data(row: TagRow) -> dict :
	return {"id"         : str(row.id), "name" : row.name, "answer" : {"text" : row.text, "embed_id" : text_id(row.embed_id)},
	        "updated_at" : row.updated_at.isoformat()}


def require_tag(guildid: int, tagid: int) -> TagRow :
	row = TagTransactions().get(guildid, tagid) if tagid <= MAX_ID else None
	if row is None :
		raise not_found("Tag")
	return row


@router.get("/automation/{guildid}/tags")
async def list_tags(guildid: int, by: discord.Member = asks(AUTOMATION, scope=MANAGE_TAGS)) :
	"""The tags, by name."""
	return {"tags"   : [tag_data(row) for row in TagTransactions().for_server(guildid)], "placeholders" : MESSAGE_PLACEHOLDERS,
	        "limits" : {"name" : 50, "text" : DISCORD_MESSAGE_LIMIT}}


@router.post("/automation/{guildid}/tags", status_code=201)
async def add_tag(guildid: int, new: NewTag, by: discord.Member = asks(AUTOMATION, scope=MANAGE_TAGS)) :
	"""Makes a tag."""
	name = Tags.create(by, new.name, reply(by.guild, new.answer))
	return tag_data(TagTransactions().by_name(guildid, name))


@router.put("/automation/{guildid}/tags/{tagid}")
async def change_tag(guildid: int, tagid: int, change: TagChange, by: discord.Member = asks(AUTOMATION, scope=MANAGE_TAGS)) :
	"""Changes a tag's answer. Its name stays."""
	Tags.change(by, require_tag(guildid, tagid).name, reply(by.guild, change.answer))
	return tag_data(require_tag(guildid, tagid))


@router.delete("/automation/{guildid}/tags/{tagid}")
async def remove_tag(guildid: int, tagid: int, by: discord.Member = asks(AUTOMATION, scope=MANAGE_TAGS)) :
	"""Deletes a tag for good."""
	row = require_tag(guildid, tagid)
	Tags.remove(by, row.name)
	return {"message" : f"Tag {row.name} removed"}
