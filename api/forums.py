"""Forums for the dashboard (runbook item 11-3): what `/forum`, `/cleanup` and `/keepalive` set up.

A forum is named by its channel ID in the URL, and everything below it belongs to that forum. Patterns, duplicates,
reply-time alerts and clean-up need premium, as in Discord. The commands that do something at once instead of setting
something up (recover, copy, purge) have no route.
"""
from enum import StrEnum
from typing import Annotated

import discord
from fastapi import HTTPException
from pydantic import Field, StrictBool

from api.helpers.setup import Body, FORUM, Id, MAX_ID, asks, channel_of, log, must_be_saved, not_found, role_of, \
	setup_router, text_id, text_ids, thread_or_channel_of
from classes.automation.common import Refused
from classes.discordcontrollers.forum import ForumSettings, KeepAlive, Nudge, Sla, Solved, TagRules, Templates
from classes.discordcontrollers.forum.TagRules import RuleType
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import FORUMS
from data.enums.CleanUpTypes import CleanUpTypes
from data.enums.PatternTypes import ForumPatterns
from database.database import Forums
from database.transactions.ForumCleanupTransactions import ForumCleanupTransactions
from database.transactions.ForumTagRuleTransactions import ForumTagRuleTransactions
from database.transactions.ForumTemplateTransactions import ForumTemplateTransactions
from database.transactions.ForumTransactions import ForumTransactions
from resources.configs.ConfigMapping import ConfigMapping
from resources.configs.Limits import FREE_BLACKLIST_WORD_LIMIT, REGEX_MAX_LIMIT, REGEX_MIN_LIMIT

router = setup_router()

Days = Annotated[int, Field(ge=1, le=Nudge.MAX_DAYS)]
# The same clean-ups as the commands, by the name of the command.
CLEANUPS = {"abandoned" : CleanUpTypes.ABANDONED, "old" : CleanUpTypes.OLD, "inactivity" : CleanUpTypes.INACTIVITY,
            "regex" : CleanUpTypes.REGEX, "missing_starter" : CleanUpTypes.MISSING}
CleanupName = StrEnum("CleanupName", {name.upper() : name for name in CLEANUPS})


class NewForum(Body) :
	"""The forum to set up."""
	forum_id: Id


class ForumChanges(Body) :
	"""What to change; anything left out stays."""
	# Null or empty takes the reminder away.
	reminder: Annotated[str, Field(max_length=ForumSettings.MAX_REMINDER)] | None = None
	minimum_characters: Annotated[int, Field(ge=0, le=4000)] = 0
	duplicates: StrictBool = True


class SolvedSettings(Body) :
	"""What /forum solved asks. `create_tag` makes a Solved tag if the forum has none."""
	lock: StrictBool | None = None
	create_tag: StrictBool = False


class NudgeSettings(Body) :
	"""What /forum nudge asks."""
	enabled: StrictBool
	ask_days: Days | None = None
	stale_days: Days | None = None
	close_days: Days | None = None


class SlaSettings(Body) :
	"""What /forum sla asks."""
	enabled: StrictBool
	hours: Annotated[int, Field(ge=1, le=Sla.MAX_HOURS)] | None = None
	channel_id: Id | None = None


class NewPattern(Body) :
	"""A regex, or with the action BLACKLIST a word to block; its name is then the word."""
	name: Annotated[str, Field(max_length=256)] = ""
	pattern: Annotated[str, Field(min_length=1, max_length=256)]
	action: ForumPatterns


class NewTagRule(Body) :
	"""A tag rule. `tags` are tag IDs or names; which of the other fields count depends on the type."""
	type: RuleType
	tags: Annotated[list[str], Field(max_length=3)] = []
	minimum: Annotated[int, Field(ge=1, le=Solved.MAX_TAGS)] = 1
	pattern: str = ""
	role_id: Id | None = None
	channel_id: Id | None = None
	cooldown: Annotated[int, Field(ge=1, le=TagRules.MAX_COOLDOWN)] = TagRules.DEFAULT_COOLDOWN


class NewQuestion(Body) :
	"""A question for the form."""
	question: Annotated[str, Field(min_length=1, max_length=Templates.MAX_QUESTION)]
	required: StrictBool = True


class CleanupSettings(Body) :
	"""`days` is for old, inactivity and regex; `pattern` only for regex."""
	days: Annotated[int, Field(le=36500)] | None = None
	pattern: str | None = None


class NewKeepAlive(Body) :
	"""A thread, or a channel for all its threads."""
	target_id: Id


# == Helpers ==

def premium_only(by: discord.Member) -> None :
	if not AccessControl().is_premium(by.guild.id) :
		raise HTTPException(status_code=403, detail="This is a premium feature")


def forum_of(by: discord.Member, forum_id: int) -> discord.ForumChannel :
	"""The server's forum, once it's set up with the bot."""
	forum = channel_of(by.guild, forum_id, FORUM)
	try :
		ForumSettings.require(forum)
	except Refused as refused :
		raise HTTPException(status_code=409, detail=f"{forum.name} isn't set up with the bot yet. Add it first") from refused
	return forum


def stored_forum(by: discord.Member, forum_id: int) -> Forums :
	"""The settings of a forum of this server, also when the channel itself is gone."""
	row = ForumTransactions().get(forum_id) if forum_id <= MAX_ID else None
	if row is None or row.server_id != by.guild.id :
		raise not_found("Forum")
	return row


def as_data(row: Forums, forum: discord.ForumChannel | None) -> dict :
	"""Everything that is set up for a forum. `exists` is False when the channel was deleted or the bot can't see it."""
	return {
		"id"                 : str(row.id),
		"name"               : forum.name if forum else row.name,
		"exists"             : forum is not None,
		"tags"               : [{"id" : str(tag.id), "name" : tag.name} for tag in forum.available_tags] if forum else [],
		"reminder"           : row.reminder,
		"minimum_characters" : row.minimum_characters,
		"duplicates"         : row.duplicates,
		"solved"             : {"tag_id" : text_id(row.solved_tag_id), "lock" : row.lock_on_solve},
		"nudge"              : {"enabled"    : row.nudge_enabled, "ask_days" : row.nudge_ask_days,
		                        "stale_days" : row.nudge_stale_days, "close_days" : row.nudge_close_days,
		                        "tag_id"     : text_id(row.stale_tag_id)},
		"sla"                : {"enabled" : row.sla_hours is not None, "hours" : row.sla_hours},
		"patterns"           : [{"id" : str(p.id), "name" : p.name, "pattern" : p.pattern, "action" : p.action}
		                        for p in ForumTransactions().get_all_patterns(row.id)],
		"tag_rules"          : [{"id"         : str(rule.id), "type" : rule.rule_type, "tags" : text_ids(TagRules.tag_ids(rule)),
		                         "minimum"    : rule.minimum, "pattern" : rule.pattern, "role_id" : text_id(rule.alert_role),
		                         "channel_id" : text_id(rule.alert_channel), "cooldown" : rule.cooldown}
		                        for rule in ForumTagRuleTransactions().for_forum(row.id)],
		"template"           : [{"number" : q.position, "question" : q.question, "required" : q.required}
		                        for q in ForumTemplateTransactions().questions(row.id)],
		"cleanup"            : {name : {"days" : found.days or None, "pattern" : found.extra}
		                        for name, kind in CLEANUPS.items() for found in row.cleanup if found.key == kind},
	}


def answer(by: discord.Member, forum_id: int) -> dict :
	"""The forum as it is stored now."""
	return as_data(stored_forum(by, forum_id), by.guild.get_channel(forum_id))


# == Forums ==

@router.get("/forums/{guildid}")
async def list_forums(guildid: int, by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""The forums that are set up, with everything set for them, and the limits."""
	return {
		"forums"         : [as_data(row, by.guild.get_channel(row.id)) for row in ForumTransactions().get_all(guildid)],
		"sla_channel_id" : text_id(ConfigData().get_key(guildid, ConfigMapping.FORUM_SLA_CHANNEL)),
		"cleanup_on"     : ForumSettings.cleanup_is_on(guildid),
		"premium"        : AccessControl().is_premium(guildid),
		"limits"         : {"free_patterns" : FREE_BLACKLIST_WORD_LIMIT, "reminder" : ForumSettings.MAX_REMINDER,
		                    "regex_min"     : REGEX_MIN_LIMIT, "regex_max" : REGEX_MAX_LIMIT,
		                    "questions"     : Templates.MAX_QUESTIONS, "question" : Templates.MAX_QUESTION,
		                    "nudge_days"    : Nudge.MAX_DAYS, "sla_hours" : Sla.MAX_HOURS, "tags" : Solved.MAX_TAGS,
		                    "alert_cooldown" : TagRules.MAX_COOLDOWN},
	}


@router.post("/forums/{guildid}", status_code=201)
async def add_forum(guildid: int, new: NewForum, by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Sets a forum up with the bot. Adding it again changes nothing."""
	forum = channel_of(by.guild, new.forum_id, FORUM)
	ForumSettings.add(guildid, forum)
	ForumSettings.forget()
	log(by, f"forum {forum.name}", "added")
	return answer(by, forum.id)


@router.put("/forums/{guildid}/{forumid}")
async def change_forum(guildid: int, forumid: int, changes: ForumChanges,
                       by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Changes the reminder, the minimum number of characters, or whether duplicate posts are allowed (premium)."""
	forum, given = forum_of(by, forumid), changes.given()
	if "duplicates" in given :
		premium_only(by)
	if "reminder" in given and not (given["reminder"] or "").strip() :
		del given["reminder"]
		ForumTransactions().remove_reminder(forumid)
	if given :
		ForumTransactions().update(forumid, **given)
	if changes.model_fields_set :
		log(by, f"forum {forum.name}", f"changed {', '.join(sorted(changes.model_fields_set))}")
	return answer(by, forumid)


@router.delete("/forums/{guildid}/{forumid}")
async def remove_forum(guildid: int, forumid: int, by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Removes the forum from the bot, with everything set for it. The channel itself stays."""
	row = stored_forum(by, forumid)
	ForumTransactions().delete(forumid)
	ForumSettings.forget()
	log(by, f"forum {row.name}", None)
	return {"message" : f"Forum {row.name} removed"}


@router.put("/forums/{guildid}/{forumid}/solved")
async def set_solved(guildid: int, forumid: int, settings: SolvedSettings,
                     by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Finds or makes the Solved tag, and sets whether solved posts are locked. `note` says what didn't work."""
	forum = forum_of(by, forumid)
	_, problem = await Solved.set_up(forum, by, settings.create_tag, settings.lock)
	log(by, f"solved posts in {forum.name}", "changed")
	return answer(by, forumid) | {"note" : problem}


@router.put("/forums/{guildid}/{forumid}/nudge")
async def set_nudge(guildid: int, forumid: int, settings: NudgeSettings,
                    by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Switches the questions about quiet posts on or off. `note` says what didn't work."""
	forum = forum_of(by, forumid)
	problem = await Nudge.set_up(forum, by, settings.enabled, settings.ask_days, settings.stale_days, settings.close_days)
	log(by, f"quiet posts in {forum.name}", "ON" if settings.enabled else "OFF")
	return answer(by, forumid) | {"note" : problem}


@router.put("/forums/{guildid}/{forumid}/sla")
async def set_sla(guildid: int, forumid: int, settings: SlaSettings,
                  by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Premium: switches the reply-time alerts on or off. The channel is one for the whole server."""
	premium_only(by)
	forum, channel = forum_of(by, forumid), channel_of(by.guild, settings.channel_id)
	if settings.enabled :
		Sla.switch_on(guildid, forum, settings.hours, channel)
	else :
		Sla.switch_off(forum)
	log(by, f"reply-time alerts in {forum.name}", "ON" if settings.enabled else "OFF")
	return answer(by, forumid)


# == Patterns and blocked words ==

@router.post("/forums/{guildid}/{forumid}/patterns", status_code=201)
async def add_pattern(guildid: int, forumid: int, new: NewPattern,
                      by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Adds a regex (premium), or with the action BLACKLIST a blocked word (free)."""
	forum = forum_of(by, forumid)
	if new.action == ForumPatterns.blacklist :
		name = pattern = new.pattern
	else :
		premium_only(by)
		if not new.name.strip() :
			raise HTTPException(status_code=422, detail="A pattern needs a name")
		name, pattern = new.name, ForumSettings.check_pattern(new.pattern)
	row = ForumSettings.save_pattern(guildid, forum, name, pattern, new.action)
	must_be_saved(row and row.id)
	log(by, f"{'blocked word' if new.action == ForumPatterns.blacklist else 'pattern'} in {forum.name}", "added")
	return answer(by, forumid)


@router.delete("/forums/{guildid}/{forumid}/patterns/{patternid}")
async def remove_pattern(guildid: int, forumid: int, patternid: int,
                         by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Removes a pattern or blocked word."""
	row = stored_forum(by, forumid)
	found = next((p for p in ForumTransactions().get_all_patterns(forumid) if p.id == patternid), None)
	if found is None :
		raise not_found("Pattern")
	if found.action != ForumPatterns.blacklist :
		premium_only(by)
	ForumTransactions().remove_pattern(patternid)
	log(by, f"pattern in {row.name}", None)
	return {"message" : "Pattern removed"}


# == Tag rules ==

@router.post("/forums/{guildid}/{forumid}/tagrules", status_code=201)
async def add_tag_rule(guildid: int, forumid: int, new: NewTagRule,
                       by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Adds a tag rule. A forum has one `require` rule: a new one replaces it."""
	forum = forum_of(by, forumid)
	role, channel = role_of(by.guild, new.role_id), channel_of(by.guild, new.channel_id)
	if new.type in (RuleType.AUTOTAG, RuleType.ALERT) and len(new.tags) != 1 :
		raise HTTPException(status_code=422, detail="Pick one tag")
	match new.type :
		case RuleType.REQUIRE :
			TagRules.add_require(forum, new.minimum)
		case RuleType.FORBID :
			TagRules.add_forbid(forum, new.tags)
		case RuleType.AUTOTAG :
			TagRules.add_autotag(forum, new.tags[0], new.pattern)
		case RuleType.ALERT :
			TagRules.add_alert(forum, new.tags[0], role, channel, new.cooldown)
	log(by, f"{new.type} tag rule in {forum.name}", "added")
	return answer(by, forumid)


@router.delete("/forums/{guildid}/{forumid}/tagrules/{ruleid}")
async def remove_tag_rule(guildid: int, forumid: int, ruleid: int,
                          by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Removes a tag rule."""
	row = stored_forum(by, forumid)
	if ruleid > MAX_ID or not ForumTagRuleTransactions().delete(forumid, ruleid) :
		raise not_found("Tag rule")
	log(by, f"tag rule {ruleid} in {row.name}", None)
	return {"message" : f"Tag rule {ruleid} removed"}


# == Forms ==

@router.post("/forums/{guildid}/{forumid}/template", status_code=201)
async def add_question(guildid: int, forumid: int, new: NewQuestion,
                       by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Adds a question at the end of the form for new posts."""
	forum = forum_of(by, forumid)
	Templates.add_question(forum, new.question, new.required)
	log(by, f"form for posts in {forum.name}", "question added")
	return answer(by, forumid)


@router.delete("/forums/{guildid}/{forumid}/template/{number}")
async def remove_question(guildid: int, forumid: int, number: int,
                          by: discord.Member = asks(FORUMS, permission="manage_guild")) :
	"""Removes a question by its number; the ones after it move up."""
	row = stored_forum(by, forumid)
	if number > MAX_ID or not ForumTemplateTransactions().remove(forumid, number) :
		raise not_found("Question")
	log(by, f"form for posts in {row.name}", "question removed")
	return answer(by, forumid)


# == Clean-up ==

@router.put("/forums/{guildid}/{forumid}/cleanup/{kind}")
async def set_cleanup(guildid: int, forumid: int, kind: CleanupName, settings: CleanupSettings,
                      by: discord.Member = asks(FORUMS, permission="manage_channels")) :
	"""Premium: switches a clean-up on: abandoned, old, inactivity, regex or missing_starter."""
	premium_only(by)
	forum = channel_of(by.guild, forumid, FORUM)
	if not ForumSettings.cleanup_is_on(guildid) :
		raise Refused(ForumSettings.CLEANUP_OFF)
	key = CLEANUPS[kind]
	ForumSettings.check_cleanup(key, settings.days, settings.pattern)
	ForumSettings.save_cleanup(guildid, forum, key, settings.days if key in ForumSettings.WITH_DAYS else None,
	                           settings.pattern if key == CleanUpTypes.REGEX else None)
	log(by, f"{kind} clean-up in {forum.name}", "ON")
	return answer(by, forumid)


@router.delete("/forums/{guildid}/{forumid}/cleanup/{kind}")
async def remove_cleanup(guildid: int, forumid: int, kind: CleanupName,
                         by: discord.Member = asks(FORUMS, permission="manage_channels")) :
	"""Premium: switches a clean-up off."""
	premium_only(by)
	row = stored_forum(by, forumid)
	if not ForumSettings.cleanup_is_on(guildid) :
		raise Refused(ForumSettings.CLEANUP_OFF)
	if not ForumCleanupTransactions().delete(forumid, CLEANUPS[kind]) :
		raise not_found("Clean-up")
	log(by, f"{kind} clean-up in {row.name}", None)
	return answer(by, forumid)


# == Keep-alive ==

@router.get("/keepalive/{guildid}")
async def list_keep_alive(guildid: int, by: discord.Member = asks(FORUMS, permission="manage_threads")) :
	"""The threads and channels that stay open."""
	kept = KeepAlive.Kept(guildid)
	return {"targets"    : [{"id" : str(entry.target_id), "is_channel" : entry.is_channel} for entry in kept.entries],
	        "used"       : KeepAlive.used(by.guild, kept),
	        "free_limit" : KeepAlive.FREE_LIMIT, "premium" : AccessControl().is_premium(guildid)}


@router.post("/keepalive/{guildid}", status_code=201)
async def add_keep_alive(guildid: int, new: NewKeepAlive,
                         by: discord.Member = asks(FORUMS, permission="manage_threads")) :
	"""Keeps a thread, or every thread in a channel, open."""
	target = await thread_or_channel_of(by.guild, new.target_id,
	                                    (discord.Thread, discord.ForumChannel, discord.TextChannel))
	await KeepAlive.add(by.guild, target, by.id)
	log(by, f"keep-alive {target.id}", "added")
	return {"id" : str(target.id), "is_channel" : not isinstance(target, discord.Thread)}


@router.delete("/keepalive/{guildid}/{targetid}")
async def remove_keep_alive(guildid: int, targetid: int,
                            by: discord.Member = asks(FORUMS, permission="manage_threads")) :
	"""Lets Discord archive the thread, or the channel's threads, again."""
	if not KeepAlive.remove(guildid, targetid) :
		raise not_found("Keep-alive entry")
	log(by, f"keep-alive {targetid}", None)
	return {"message" : f"{targetid} is no longer kept alive"}
