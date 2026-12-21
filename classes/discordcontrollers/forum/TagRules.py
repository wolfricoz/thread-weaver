"""Tag rules for forum posts (section 02, roadmap item 5; runbook item 02-5). Four kinds of rule per forum:

- require: at least N tags;
- forbid: a combination of tags that may not be used together;
- autotag: adds a tag when a pattern (re2, not case-sensitive) matches the title or the first message;
- alert: pings a role and/or posts in a staff channel when a post gets a tag, with a cooldown per rule.

Require and forbid are checked on new posts and on edits to the first message. A post that breaks one gets a reply
saying what's wrong; its owner has 10 minutes to change the tags, then the post is closed (not deleted). That
timer is a timed action, so it survives a restart. Staff are exempt from both. Auto-tagging runs on new posts
only, for everyone, and before the check, so a tag it adds counts. Alerts also go out when a tag is added later.
"""
import logging
from datetime import datetime, timedelta, timezone
from enum import StrEnum

import discord
import re2
from discord_py_utilities.messages import send_message

from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.PostThreads import close_post, fetch_thread
from classes.kernel import Modules, Scheduler
from classes.kernel.Queue import Queue
from database.database import ForumTagRules
from database.transactions.ForumTagRuleTransactions import ForumTagRuleTransactions
from database.transactions.ForumThreadTransactions import ForumThreadTransactions

FIX_TIME = timedelta(minutes=10)
FIX_KIND = "tag_fix"


class RuleType(StrEnum) :
	REQUIRE = "require"
	FORBID = "forbid"
	AUTOTAG = "autotag"
	ALERT = "alert"


def tag_ids(rule: ForumTagRules) -> list[int] :
	return [int(tag) for tag in rule.tags.split(",") if tag]


def compile_pattern(pattern: str) :
	"""The pattern as re2 runs it. Raises re2.error for anything re2 can't run (look-arounds, backreferences)."""
	options = re2.Options()
	options.case_sensitive = False
	options.log_errors = False
	return re2.compile(pattern, options=options)


def describe(rule: ForumTagRules, forum: discord.ForumChannel) -> str :
	names = [f"**{discord.utils.escape_markdown(tag.name)}**" if (tag := forum.get_tag(tag_id)) else "*(deleted tag)*"
	         for tag_id in tag_ids(rule)]
	match rule.rule_type :
		case RuleType.REQUIRE :
			return f"Require at least {rule.minimum} tag(s)"
		case RuleType.FORBID :
			return f"Forbid {' + '.join(names)} together"
		case RuleType.AUTOTAG :
			return f"Add {names[0]} when the title or first message matches `{rule.pattern}`"
		case RuleType.ALERT :
			targets = [f"<@&{rule.alert_role}>" if rule.alert_role else None,
			           f"<#{rule.alert_channel}>" if rule.alert_channel else "the post"]
			return f"Alert {' in '.join(t for t in targets if t)} on {names[0]}, at most every {rule.cooldown} min"
	return rule.rule_type


def problems(rules: list[ForumTagRules], applied: set[int], forum: discord.ForumChannel) -> list[str] :
	"""What's wrong with these tags, in words for the post's owner. Empty when they're fine."""
	found = []
	for rule in rules :
		if rule.rule_type == RuleType.REQUIRE and len(applied) < rule.minimum :
			found.append(f"It needs at least {rule.minimum} tag{'s' if rule.minimum != 1 else ''} (it has {len(applied)}).")
		elif rule.rule_type == RuleType.FORBID :
			combination = tag_ids(rule)
			tags = [forum.get_tag(tag_id) for tag_id in combination]
			# A rule naming a tag that was deleted from the forum can't be broken any more.
			if all(tags) and set(combination) <= applied :
				names = " and ".join(f"**{discord.utils.escape_markdown(tag.name)}**" for tag in tags)
				found.append(f"{names} can't be used together.")
	return found


async def on_new_post(thread: discord.Thread, message: discord.Message) -> None :
	"""Auto-tag, then check the rules, then send alerts for the tags the post was made with."""
	rules = ForumTagRuleTransactions().for_forum(thread.parent_id)
	if not rules :
		return
	chosen = {tag.id for tag in thread.applied_tags}
	added = await _autotag(thread, message, rules, chosen)
	if not Solved.is_staff(message.author, thread) :
		await _enforce(thread, rules, chosen | added)
	# Tags added by auto-tagging alert through on_tags_changed, like any tag added after posting.
	alert(thread, rules, chosen)


async def on_first_message_edit(thread: discord.Thread, message: discord.Message) -> None :
	if Solved.is_staff(message.author, thread) :
		return
	rules = ForumTagRuleTransactions().for_forum(thread.parent_id)
	await _enforce(thread, rules, {tag.id for tag in thread.applied_tags})


async def on_tags_changed(thread: discord.Thread, added: set[int]) -> None :
	"""Alerts for newly added tags, and stops the 10-minute timer once the tags are fine."""
	rules = ForumTagRuleTransactions().for_forum(thread.parent_id)
	if not rules :
		return
	alert(thread, rules, added)
	if not problems(rules, {tag.id for tag in thread.applied_tags}, thread.parent) \
			and Scheduler.cancel(thread.guild.id, FIX_KIND, target_id=thread.id) :
		await send_message(thread, "✅ The tags are fine now, so this post stays open.")


async def _autotag(thread: discord.Thread, message: discord.Message, rules: list[ForumTagRules],
                   chosen: set[int]) -> set[int] :
	room = Solved.MAX_TAGS - len(chosen)
	add: list[discord.ForumTag] = []
	for rule in rules :
		if len(add) >= room :
			break
		if rule.rule_type != RuleType.AUTOTAG :
			continue
		tag = thread.parent.get_tag(tag_ids(rule)[0])
		if tag is None or tag.id in chosen or tag in add :
			continue
		try :
			regex = compile_pattern(rule.pattern)
		except re2.error as e :
			logging.warning(f"Tag rule {rule.id} has a pattern re2 can't run: {e}")
			continue
		if regex.search(thread.name) or regex.search(message.content or "") :
			add.append(tag)
	if not add :
		return set()
	try :
		await thread.add_tags(*add, reason="Tag rules: automatic tag")
	except discord.Forbidden :
		await Solved.PermissionNotice.notify(thread.guild, channel=thread.parent, missing=["manage_threads"],
		                                     purpose="add tags to posts automatically")
		return set()
	return {tag.id for tag in add}


async def _enforce(thread: discord.Thread, rules: list[ForumTagRules], applied: set[int]) -> None :
	found = problems(rules, applied, thread.parent)
	if not found :
		return
	post = ForumThreadTransactions().get(thread.id)
	if post is None or post.solved_at is not None :
		return
	if Scheduler.pending(thread.guild.id, FIX_KIND, target_id=thread.id) :
		return  # already told, and the timer is running
	Scheduler.schedule(thread.guild.id, FIX_KIND, datetime.now(timezone.utc) + FIX_TIME, target_id=thread.id)
	lines = "\n".join(f"- {line}" for line in found)
	await send_message(thread, f"⚠️ <@{post.owner_id}>, this post's tags need a change:\n{lines}\n"
	                           f"Please edit the post's tags within 10 minutes, or it will be closed.")


async def close_unfixed(bot: discord.Client, action: Scheduler.Action) -> None :
	"""The timed action: closes the post if its tags still break a rule 10 minutes after the reply."""
	if not Modules.is_enabled(action.guild_id, Modules.FORUMS) :
		return
	post = ForumThreadTransactions().get(action.target_id)
	if post is None or post.solved_at is not None :
		return
	thread = await fetch_thread(bot, action.target_id)
	if thread is None or thread.archived or not isinstance(thread.parent, discord.ForumChannel) :
		return
	rules = ForumTagRuleTransactions().for_forum(post.forum_id)
	if not problems(rules, {tag.id for tag in thread.applied_tags}, thread.parent) :
		return
	await send_message(thread, "🔒 Closed: the tags weren't changed in time. Change them, then use `/post reopen`.")
	try :
		await close_post(thread, "Tag rules: tags not fixed in time")
	except discord.Forbidden :
		await Solved.PermissionNotice.notify(thread.guild, channel=thread.parent, missing=["manage_threads"],
		                                     purpose="close posts whose tags break the rules")


def alert(thread: discord.Thread, rules: list[ForumTagRules], tags: set[int]) -> None :
	"""Queues the alert of every rule for one of these tags that isn't cooling down."""
	now = datetime.now(timezone.utc)
	for rule in rules :
		if rule.rule_type != RuleType.ALERT or tag_ids(rule)[0] not in tags :
			continue
		tag = thread.parent.get_tag(tag_ids(rule)[0])
		channel = thread.guild.get_channel(rule.alert_channel) if rule.alert_channel else thread
		if tag is None or channel is None :
			continue
		if not ForumTagRuleTransactions().claim_alert(rule.id, now, timedelta(minutes=rule.cooldown)) :
			continue
		role = f"<@&{rule.alert_role}> " if rule.alert_role else ""
		# The title is a member's text: escaped, so it can't ping anyone through the bot.
		title = discord.utils.escape_mentions(discord.utils.escape_markdown(thread.name))
		where = f": **{title}** in {thread.parent.mention}\n{thread.jump_url}" if rule.alert_channel else "."
		Queue().add(send_message(channel, f"{role}🔔 Post tagged **{discord.utils.escape_markdown(tag.name)}**{where}"))
